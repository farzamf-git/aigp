"""Exercise bounded immutable template transport without any AWS calls."""
import copy
import hashlib
import io
from urllib.parse import parse_qs, urlparse

import pytest
from botocore.exceptions import ClientError

from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.test_hosting_planner import Provider, planner
from apps.console.api.tests.test_hosting_planner import hosting_module as hosting

ACCOUNT, REGION = "123456789012", "us-west-2"
BUCKET = "aigp-owned-manifests"
KEY_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{KEY_ID}"
ARTIFACTS = "aigp-bootstrap-artifacts"


def sized_template(size):
    value = {"Metadata": {"payload": ""}, "Resources": {}}
    value["Metadata"]["payload"] = "x" * (size - len(hosting.canonical(value)))
    assert len(hosting.canonical(value)) == size
    return value


@shaped("s3")
class ImmutableS3:
    def __init__(self):
        self.requests, self.objects, self.latest, self.bodies = [], {}, {}, []
        self.tamper = {}
        self.version = "revision/+=one"
        self.after_latest = None
        self.conflict = "PreconditionFailed"
        self.sse_s3 = False
        self.versioning = {"Status": "Enabled"}
        self.encryption = [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]

    def get_bucket_versioning(self, **request):
        self.requests.append(("versioning", request.copy()))
        assert request == {"Bucket": ARTIFACTS, "ExpectedBucketOwner": ACCOUNT}
        return self.versioning

    def get_bucket_encryption(self, **request):
        self.requests.append(("encryption", request.copy()))
        assert request == {"Bucket": ARTIFACTS, "ExpectedBucketOwner": ACCOUNT}
        return {"ServerSideEncryptionConfiguration": {"Rules": self.encryption}}

    def encryption_headers(self):
        return {"ServerSideEncryption": "AES256"} if self.sse_s3 else {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": KEY}

    def put_object(self, **request):
        self.requests.append(("put", request.copy()))
        assert request["ExpectedBucketOwner"] == ACCOUNT
        assert request["IfNoneMatch"] == "*"
        assert {name: request.get(name) for name in ("ServerSideEncryption", "SSEKMSKeyId") if name in request} \
            == self.encryption_headers()
        assert request["ContentType"] == "application/json"
        assert request["ChecksumSHA256"] == hosting.base64.b64encode(
            hashlib.sha256(request["Body"]).digest(),
        ).decode()
        identity = request["Bucket"], request["Key"]
        if identity in self.latest:
            raise ClientError({"Error": {"Code": self.conflict, "Message": "exists"}}, "PutObject")
        self.latest[identity] = self.version
        self.objects[(*identity, self.version)] = bytes(request["Body"])
        return {"VersionId": self.version}

    def get_object(self, **request):
        self.requests.append(("get", request.copy()))
        assert request["ExpectedBucketOwner"] == ACCOUNT
        identity = request["Bucket"], request["Key"]
        version = request.get("VersionId", self.latest[identity])
        content = self.objects[(*identity, version)]
        body = io.BytesIO(content)
        self.bodies.append(body)
        response = {
            "VersionId": version, "ContentLength": len(content), "Body": body,
            "ChecksumSHA256": hosting.base64.b64encode(hashlib.sha256(content).digest()).decode(),
            **self.encryption_headers(),
        }
        if "VersionId" in request:
            assert request["ChecksumMode"] == "ENABLED"
            response.update(self.tamper)
        elif self.after_latest:
            self.after_latest(identity)
        return response

    def head_object(self, **request):
        raise AssertionError("Exact template publication must not use a mutable latest-version HeadObject")


@shaped("cloudformation")
class CloudFormation(Provider):
    def __init__(self, *args):
        super().__init__(*args)
        self.validations, self.executions, self.inventories = [], [], []

    def validate_template(self, **request):
        self.validations.append(request)
        return {}

    def list_stack_resources(self, **request):
        self.inventories.append(request)
        assert request == {"StackName": "owned-stack"}
        return {"StackResourceSummaries": [
            {"LogicalResourceId": "ConsoleManifestBucket", "PhysicalResourceId": BUCKET,
             "ResourceType": "AWS::S3::Bucket"},
            {"LogicalResourceId": "ConsoleKey", "PhysicalResourceId": KEY_ID,
             "ResourceType": "AWS::KMS::Key"},
        ]}

    def execute_change_set(self, **request):
        self.executions.append(request)

    def describe_stack_resource(self, **request):
        assert request == {"StackName": "owned-stack-artifacts", "LogicalResourceId": "Artifacts"}
        return {"StackResourceDetail": {"PhysicalResourceId": ARTIFACTS}}


def configured(tmp_path, provider=None):
    host = planner(tmp_path, provider or CloudFormation())
    host.s3 = ImmutableS3()
    host.stack_state = lambda name: {
        "StackStatus": "UPDATE_COMPLETE", "StackName": "owned-stack",
        "StackId": "existing-stack",
        "Outputs": [{"OutputKey": "ConsoleManifestBucketName", "OutputValue": BUCKET}],
    }
    return host


@pytest.mark.parametrize("size", [100, hosting.INLINE_TEMPLATE_BYTES])
def test_small_templates_remain_inline_without_object_io(tmp_path, size):
    host = configured(tmp_path)
    value = sized_template(size)
    receipt = host.create_plan(value, host.stack)
    expected = {"TemplateBody": hosting.canonical(value).decode()}
    assert host.cfn.validations == [expected]
    assert host.cfn.create_parameters["TemplateBody"] == expected["TemplateBody"]
    assert "TemplateURL" not in host.cfn.create_parameters
    assert host.s3.requests == [] and host.cfn.inventories == []
    assert receipt["template_transport"] == {
        "method": "TemplateBody", "bytes": size, "sha256": receipt["template_sha256"],
    }
    host.execute_plan(receipt)
    assert host.cfn.executions == [{"ChangeSetName": "owned-change-set"}]


def test_large_template_uses_identical_version_url_for_validation_plan_and_execution(tmp_path):
    host = configured(tmp_path)
    value = {"Metadata": {"payload": "é" * 30_000}, "Resources": {}}
    receipt = host.create_plan(value, host.stack)
    transport = receipt["template_transport"]
    assert transport["bytes"] == len(hosting.canonical(value)) > hosting.INLINE_TEMPLATE_BYTES
    assert transport["sha256"] == hashlib.sha256(hosting.canonical(value)).hexdigest()
    assert transport["expected_bucket_owner"] == ACCOUNT
    assert transport["encryption_key_arn"] == KEY and transport["exact_readback_verified"] is True
    parsed = urlparse(transport["url"])
    assert parsed.scheme == "https" and parsed.netloc == f"s3.{REGION}.amazonaws.com"
    assert parsed.path == f"/{BUCKET}/hosting-templates/{transport['sha256']}.json"
    assert parse_qs(parsed.query) == {"versionId": [host.s3.version]}
    assert host.cfn.validations == [{"TemplateURL": transport["url"]}]
    assert host.cfn.create_parameters["TemplateURL"] == transport["url"]
    assert "TemplateBody" not in host.cfn.create_parameters
    assert host.s3.requests[-1][1]["VersionId"] == transport["version"]
    host.execute_plan(receipt)
    assert host.s3.requests[-1][1] == {
        "Bucket": BUCKET, "Key": transport["key"], "VersionId": transport["version"],
        "ExpectedBucketOwner": ACCOUNT, "ChecksumMode": "ENABLED",
    }
    assert all(body.closed for body in host.s3.bodies)
    assert host.cfn.executions == [{"ChangeSetName": "owned-change-set"}]


@pytest.mark.parametrize("conflict", ["PreconditionFailed", "ConditionalRequestConflict"])
def test_collision_pins_version_from_one_response_even_if_latest_changes(tmp_path, conflict):
    host = configured(tmp_path)
    value = sized_template(60_000)
    host.create_plan(value, host.stack)
    original = host.s3.version
    host.s3.conflict = conflict

    def changed_latest(identity):
        host.s3.latest[identity] = "newer-version"
        host.s3.objects[(*identity, "newer-version")] = b"unreviewed replacement"

    host.s3.after_latest = changed_latest
    receipt = host.create_plan(value, host.stack)
    assert receipt["template_transport"]["version"] == original
    assert host.s3.requests[-1][1]["VersionId"] == original
    assert all(body.closed for body in host.s3.bodies)


def test_existing_conflicting_bytes_never_overwrite_or_create_a_plan(tmp_path):
    host = configured(tmp_path)
    value = sized_template(60_000)
    key = f"hosting-templates/{hashlib.sha256(hosting.canonical(value)).hexdigest()}.json"
    host.s3.latest[(BUCKET, key)] = "old-version"
    host.s3.objects[(BUCKET, key, "old-version")] = b"wrong bytes"
    with pytest.raises(ValueError, match="size differs"):
        host.create_plan(value, host.stack)
    assert host.s3.objects[(BUCKET, key, "old-version")] == b"wrong bytes"
    assert host.cfn.validations == [] and not hasattr(host.cfn, "create_parameters")
    assert [name for name, _ in host.s3.requests].count("put") == 1


@pytest.mark.parametrize("tamper", [
    {"VersionId": "different-version"}, {"ContentLength": True}, {"ContentLength": 60_001},
    {"ChecksumSHA256": "wrong"}, {"ServerSideEncryption": "AES256"},
    {"SSEKMSKeyId": KEY.replace(ACCOUNT, "999999999999")},
    {"Body": None}, {"Body": io.BytesIO(b"x" * 60_000)},
])
def test_unverified_object_response_cannot_reach_native_validation(tmp_path, tamper):
    host = configured(tmp_path)
    host.s3.tamper = tamper
    with pytest.raises(ValueError, match="Hosting artifact"):
        host.create_plan(sized_template(60_000), host.stack)
    assert host.cfn.validations == [] and not hasattr(host.cfn, "create_parameters")


@pytest.mark.parametrize("version", [None, "", "null", "x" * 1025])
def test_unversioned_template_publication_cannot_reach_validation(tmp_path, version):
    host = configured(tmp_path)
    host.s3.version = version
    with pytest.raises(ValueError, match="immutable S3 version"):
        host.create_plan(sized_template(60_000), host.stack)
    assert host.cfn.validations == []


def test_above_one_mebibyte_fails_before_any_s3_or_native_validation(tmp_path):
    host = configured(tmp_path)
    with pytest.raises(ValueError, match="bounded S3 byte limit"):
        host.create_plan(sized_template(hosting.S3_TEMPLATE_BYTES + 1), host.stack)
    assert host.s3.requests == [] and host.cfn.validations == []


def test_exact_one_mebibyte_template_remains_within_versioned_object_bound(tmp_path):
    host = configured(tmp_path)
    receipt = host.create_plan(sized_template(hosting.S3_TEMPLATE_BYTES), host.stack)
    assert receipt["template_transport"]["bytes"] == hosting.S3_TEMPLATE_BYTES
    assert receipt["template_transport"]["method"] == "TemplateURL"


@pytest.mark.parametrize("foreign", [
    KEY.replace(ACCOUNT, "999999999999"), KEY.replace(REGION, "us-east-1"), "*",
])
def test_fallback_rejects_missing_or_foreign_encryption_authority_before_upload(tmp_path, foreign):
    host = configured(tmp_path)
    host.cfn.list_stack_resources = lambda **request: {"StackResourceSummaries": [
        {"LogicalResourceId": "ConsoleManifestBucket", "PhysicalResourceId": BUCKET,
         "ResourceType": "AWS::S3::Bucket"},
        {"LogicalResourceId": "ConsoleKey", "PhysicalResourceId": foreign,
         "ResourceType": "AWS::KMS::Key"},
    ]}
    with pytest.raises(ValueError, match="existing owned manifest bucket and key"):
        host.create_plan(sized_template(60_000), host.stack)
    assert host.s3.requests == [] and host.cfn.validations == []


@pytest.mark.parametrize("action,replacement", [
    ("Remove", "False"), ("Modify", "True"), ("Modify", "Conditional"),
])
def test_version_url_transport_retains_destructive_effect_guards(tmp_path, action, replacement):
    host = configured(tmp_path, CloudFormation(action, replacement))
    with pytest.raises(ValueError, match="removals and replacements"):
        host.create_plan(sized_template(60_000), host.stack)
    assert host.cfn.executions == []


@pytest.mark.parametrize("field,value", [
    ("ConsoleManifestBucketName", None), ("ConsoleManifestBucketName", "unrelated-bucket"),
])
def test_fallback_requires_bucket_in_existing_owned_stack(tmp_path, field, value):
    host = configured(tmp_path)
    host.stack_state = lambda name: {
        "StackStatus": "UPDATE_COMPLETE", "StackName": "owned-stack",
        "Outputs": [{"OutputKey": field, "OutputValue": value}],
    }
    with pytest.raises(ValueError, match="existing owned manifest bucket"):
        host.create_plan(sized_template(60_000), host.stack)
    assert host.s3.requests == [] and host.cfn.validations == []


@pytest.mark.parametrize("field,value", [
    ("bucket", "foreign"), ("key", "unreviewed.json"), ("version", "null"),
    ("url", "https://foreign.example/template"), ("bytes", 60_001),
    ("encryption_key_arn", KEY.replace(ACCOUNT, "999999999999")),
    ("expected_bucket_owner", "999999999999"), ("sha256", "f" * 64),
    ("exact_readback_verified", False),
])
def test_transport_receipt_tampering_or_changed_object_blocks_execution(tmp_path, field, value):
    host = configured(tmp_path)
    receipt = host.create_plan(sized_template(60_000), host.stack)
    changed = copy.deepcopy(receipt)
    changed["template_transport"][field] = value
    with pytest.raises(ValueError, match="Hosting"):
        host.execute_plan(changed)
    assert host.cfn.executions == []


def test_versioned_object_change_after_plan_blocks_execution(tmp_path):
    host = configured(tmp_path)
    receipt = host.create_plan(sized_template(60_000), host.stack)
    host.s3.tamper = {"ChecksumSHA256": "wrong"}
    with pytest.raises(ValueError, match="checksum differs"):
        host.execute_plan(receipt)
    assert host.cfn.executions == []


def first_create(tmp_path, artifacts_stack=True, status="CREATE_COMPLETE"):
    host = configured(tmp_path)
    host.s3.sse_s3 = True
    artifacts = {"StackStatus": status, "StackName": "owned-stack-artifacts",
                 "Outputs": [{"OutputKey": "ArtifactBucket", "OutputValue": ARTIFACTS}]}
    host.stack_state = lambda name: artifacts if name == "owned-stack-artifacts" and artifacts_stack else None
    return host


def test_first_create_publishes_to_the_versioned_sse_s3_bootstrap_artifacts_bucket(tmp_path):
    host = first_create(tmp_path)
    receipt = host.create_plan(sized_template(60_000), host.stack)
    transport = receipt["template_transport"]
    assert transport["bucket"] == ARTIFACTS and transport["server_side_encryption"] == "AES256"
    assert transport["encryption_key_arn"] is None and transport["exact_readback_verified"] is True
    assert urlparse(transport["url"]).path == f"/{ARTIFACTS}/{transport['key']}"
    assert host.cfn.create_parameters["TemplateURL"] == transport["url"] and host.cfn.inventories == []
    host.execute_plan(receipt)
    assert host.s3.requests[-1][1]["VersionId"] == transport["version"]
    assert host.cfn.executions == [{"ChangeSetName": "owned-change-set"}]


def test_later_update_keeps_the_owned_manifest_bucket_and_never_reads_the_bootstrap_bucket(tmp_path):
    host = configured(tmp_path)
    transport = host.create_plan(sized_template(60_000), host.stack)["template_transport"]
    assert transport["bucket"] == BUCKET and transport["encryption_key_arn"] == KEY
    assert "server_side_encryption" not in transport
    assert not {"versioning", "encryption"} & {name for name, _ in host.s3.requests}


@pytest.mark.parametrize("change", [
    {"artifacts_stack": False}, {"status": "ROLLBACK_COMPLETE"}, {"versioning": {"Status": "Suspended"}},
    {"versioning": {}}, {"encryption": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]},
    {"physical": "another-bucket"},
])
def test_missing_unversioned_or_unbound_bootstrap_bucket_fails_closed_before_upload(tmp_path, change):
    host = first_create(tmp_path, change.get("artifacts_stack", True), change.get("status", "CREATE_COMPLETE"))
    host.s3.versioning = change.get("versioning", host.s3.versioning)
    host.s3.encryption = change.get("encryption", host.s3.encryption)
    if "physical" in change:
        host.cfn.describe_stack_resource = lambda **request: {"StackResourceDetail": {"PhysicalResourceId": change["physical"]}}
    with pytest.raises(ValueError, match="first-create hosting templates"):
        host.create_plan(sized_template(60_000), host.stack)
    assert "put" not in {name for name, _ in host.s3.requests} and host.cfn.validations == []


def test_first_create_receipt_cannot_swap_sse_s3_for_a_kms_claim(tmp_path):
    host = first_create(tmp_path)
    receipt = host.create_plan(sized_template(60_000), host.stack)
    receipt["template_transport"]["encryption_key_arn"] = KEY
    with pytest.raises(ValueError, match="owned authority"):
        host.execute_plan(receipt)
    assert host.cfn.executions == []


def test_an_owner_stack_change_set_carries_the_tag_policy_tags_and_names_its_iam_resources(tmp_path):
    """T4.1: aigp-np-gw-key's live tags were empty; the plan sets the tag policy's, capability gateway."""
    host = configured(tmp_path)
    host.environment = "np"
    template = hosting.load_planned_template(hosting.ROOT / "apps/console/infra/templates/np-gateway-key.yaml", "np")
    host.create_plan(template, "aigp-np-gw-key", capability="gateway", parameters=[
        {"ParameterKey": "GatewayName", "ParameterValue": hosting.environment_config("np")["gateway"]["name"]}])
    tags = {item["Key"]: item["Value"] for item in host.cfn.create_parameters["Tags"]}
    assert {key: tags[key] for key in ("aigp:project", "aigp:owner", "aigp:managed-by", "aigp:capability",
                                       "aigp:environment")} == {
        "aigp:project": "AIGP", "aigp:owner": "AIGP", "aigp:managed-by": "cloudformation",
        "aigp:capability": "gateway", "aigp:environment": "np"}
    assert host.cfn.create_parameters["Capabilities"] == ["CAPABILITY_IAM", "CAPABILITY_AUTO_EXPAND"]
    named = {"Resources": {"LiveCheckRole": {"Type": "AWS::IAM::Role", "Properties": {"RoleName": "aigp-np-live-check"}}}}
    host.create_plan(named, "aigp-np-bootstrap", capability="bootstrap")  # the bootstrap's named roles
    assert host.cfn.create_parameters["Capabilities"] == ["CAPABILITY_NAMED_IAM", "CAPABILITY_AUTO_EXPAND"]
