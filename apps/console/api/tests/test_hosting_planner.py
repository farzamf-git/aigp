"""Exercise hosting guard failures independently of AWS and rendered source."""
import importlib.util
import json
from pathlib import Path

import pytest
import yaml
from botocore.exceptions import ClientError

from apps.console.api.tests.aws_shapes import shaped

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("console_hosting", ROOT / "apps/console/infra/tools/host.py")
hosting_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosting_module)


def test_rendered_directory_condition_retains_cloudformation_condition_reference():
    template = yaml.load(
        (ROOT / "apps/console/infra/templates/console.yaml").read_text(),
        Loader=hosting_module.CfnLoader,
    )
    condition = template["Conditions"]["HasCognitoDirectory"]
    assert condition["Fn::And"][0] == {
        "Fn::Equals": [{"Ref": "EnableIdentityDirectory"}, "true"],
    }
    assert condition["Fn::And"][1]["Fn::Or"][0] == {
        "Condition": "UsesBuiltInCognito",
    }
    assert "Fn::Condition" not in hosting_module.canonical(template).decode()


@shaped("cloudformation")
class Provider:
    def __init__(self, action="Modify", replacement="False"):
        self.action, self.replacement = action, replacement

    def validate_template(self, **params):
        return {}

    def create_change_set(self, **params):
        self.create_parameters = params
        return {"Id": "owned-change-set", "StackId": "existing-stack"}

    def get_waiter(self, name):
        return self

    def wait(self, **params):
        pass

    def describe_change_set(self, **params):
        return {"StackId": "existing-stack", "ExecutionStatus": "AVAILABLE", "Changes": [
            {"ResourceChange": {"Action": self.action, "LogicalResourceId": "Marker", "Replacement": self.replacement}}
        ]}

    def describe_events(self, **params):
        return {"OperationEvents": []}


def planner(tmp_path, provider):
    host = object.__new__(hosting_module.Hosting)
    host.cfn, host.bundle = provider, tmp_path
    host.stack = "owned-stack"
    host.account, host.region, host.identity = "123456789012", "us-west-2", {"Arn": "executor:owner"}
    host.stack_state = lambda name: {"StackStatus": "UPDATE_COMPLETE"}
    return host


def test_resolved_effects_and_owned_preparation_are_bound_to_receipt(tmp_path):
    host = planner(tmp_path, Provider())
    receipt = host.create_plan({"Resources": {}}, "owned-stack")
    assert receipt["account"] == host.account
    assert receipt["principal_arn"] == host.identity["Arn"]
    assert receipt["effects"][0]["ResourceChange"]["Replacement"] == "False"
    assert len(list((tmp_path / "prepared-operations").glob("*.json"))) == 1


def preparation_record(tmp_path):
    records = list((tmp_path / "prepared-operations").glob("*.json"))
    assert len(records) == 1
    return json.loads(records[0].read_text())


def test_provider_create_cannot_run_before_exact_preparation_is_saved(tmp_path):
    provider = Provider()
    original = provider.create_change_set

    def create(**request):
        record = preparation_record(tmp_path)
        assert record["state"] == "create_requested"
        assert record["change_set_name"] == request["ChangeSetName"]
        assert record["client_token"] == request["ClientToken"]
        assert record["request_sha256"] == hosting_module.hashlib.sha256(
            hosting_module.canonical(request)
        ).hexdigest()
        return original(**request)

    provider.create_change_set = create
    planner(tmp_path, provider).create_plan({"Resources": {}}, "owned-stack")
    record = preparation_record(tmp_path)
    assert record["state"] == "prepared"
    assert record["create_response"]["Id"] == "owned-change-set"
    assert record["preview_response"]["ExecutionStatus"] == "AVAILABLE"


def test_journal_failure_prevents_provider_create(tmp_path, monkeypatch):
    provider = Provider()

    def unavailable(*args):
        raise OSError("evidence storage unavailable")

    monkeypatch.setattr(hosting_module, "save", unavailable)
    with pytest.raises(OSError, match="evidence storage unavailable"):
        planner(tmp_path, provider).create_plan({"Resources": {}}, "owned-stack")
    assert not hasattr(provider, "create_parameters")


def test_create_error_retains_complete_provider_response_and_owned_name(tmp_path):
    response = {
        "Error": {"Code": "ValidationError", "Message": "ContentKey violates AllowedPattern"},
        "ResponseMetadata": {
            "RequestId": "actual-provider-request", "HTTPStatusCode": 400,
            "HTTPHeaders": {"x-amzn-requestid": "actual-provider-request"},
            "RetryAttempts": 0,
        },
    }
    error = ClientError(response, "CreateChangeSet")
    provider = Provider()

    def rejected(**request):
        provider.create_parameters = request
        raise error

    provider.create_change_set = rejected
    with pytest.raises(ClientError) as raised:
        planner(tmp_path, provider).create_plan({"Resources": {}}, "owned-stack")
    assert raised.value is error
    record = preparation_record(tmp_path)
    assert record["state"] == "create_error"
    assert record["provider_error_response"] == response
    assert record["change_set_name"] == provider.create_parameters["ChangeSetName"]
    assert "change_set_arn" not in record


def test_lost_create_response_retains_exact_reconciliation_handle(tmp_path):
    provider = Provider()

    def lost(**request):
        provider.create_parameters = request
        raise TimeoutError("response lost")

    provider.create_change_set = lost
    with pytest.raises(TimeoutError):
        planner(tmp_path, provider).create_plan({"Resources": {}}, "owned-stack")
    record = preparation_record(tmp_path)
    assert record["state"] == "create_response_unavailable"
    assert record["exception_type"] == "TimeoutError"
    assert record["change_set_name"] == provider.create_parameters["ChangeSetName"]
    assert record["client_token"] == provider.create_parameters["ClientToken"]


@pytest.mark.parametrize("previous", [False, True])
def test_invalid_artifact_key_is_rejected_before_template_or_change_set_write(tmp_path, previous):
    provider = Provider()
    host = planner(tmp_path, provider)
    key = "installation/layer.zip"
    parameters = [{"ParameterKey": "ContentKey", "ParameterValue": key}]
    if previous:
        host.stack_state = lambda name: {
            "StackStatus": "UPDATE_COMPLETE",
            "Parameters": [{"ParameterKey": "ContentKey", "ParameterValue": key}],
        }
        parameters = [{"ParameterKey": "ContentKey", "UsePreviousValue": True}]
    host.template_transport = lambda *args: pytest.fail("invalid key reached artifact port")
    template = {
        "Resources": {},
        "Parameters": {
            "ContentKey": {
                "Type": "String",
                "AllowedPattern": r"^approved-applications/layers/[a-f0-9]{64}\.zip$",
            },
        },
    }
    with pytest.raises(ValueError, match="AllowedPattern"):
        host.create_plan(template, "owned-stack", parameters)
    assert not hasattr(provider, "create_parameters")
    assert not (tmp_path / "prepared-operations").exists()


def test_hosting_preserves_existing_tags_and_adds_platform_provenance(tmp_path):
    provider = Provider()
    host = planner(tmp_path, provider)
    host.stack_state = lambda name: {"StackStatus": "UPDATE_COMPLETE",
                                     "Tags": [{"Key": "owner", "Value": "existing-platform-team"}]}
    host.create_plan({"Resources": {}}, "owned-stack-artifacts")
    tags = {item["Key"]: item["Value"] for item in provider.create_parameters["Tags"]}
    assert tags["owner"] == "existing-platform-team"
    assert tags["aigp:project"] == "AIGP"
    assert tags["aigp:layer"] == "platform"
    assert tags["aigp:purpose"] == "operational"
    assert tags["aigp:capability"] == "artifacts"


@pytest.mark.parametrize(("action", "replacement"), [("Remove", "False"), ("Modify", "True"), ("Modify", "Conditional")])
def test_destructive_or_unresolved_effects_remain_blocked(tmp_path, action, replacement):
    host = planner(tmp_path, Provider(action, replacement))
    with pytest.raises(ValueError, match="removals and replacements"):
        host.create_plan({"Resources": {}}, "owned-stack")
    record = preparation_record(tmp_path)
    assert record["state"] == "preview_observed"
    assert record["preview_response"]["Changes"][0]["ResourceChange"]["Action"] == action
    assert record["preview_response"]["Changes"][0]["ResourceChange"]["Replacement"] == replacement


def test_changed_provider_effects_cannot_consume_a_saved_receipt(tmp_path):
    host = planner(tmp_path, Provider())
    receipt = host.create_plan({"Resources": {}}, "owned-stack")
    host.cfn.replacement = "True"
    with pytest.raises(ValueError, match="changed or is unavailable"):
        host.execute_plan(receipt)


def configured_host(tmp_path):
    host = planner(tmp_path, Provider())
    host.check_bundle = lambda: {"lambda_sha256": "digest", "source_revision": "a" * 40}
    host.upload = lambda *args: "version"
    host.stack_state = lambda name: (
        {"Outputs": [{"OutputKey": "ArtifactBucket", "OutputValue": "private-assets"}]}
        if name.endswith("-artifacts") else
        {"Parameters": [{"ParameterKey": "JwtIssuer", "ParameterValue": "https://shared.example"},
                        {"ParameterKey": "UseExternalIdentity", "ParameterValue": "true"}]}
    )
    captured = {}
    def create_plan(template, name, parameters):
        captured["parameters"] = parameters
        return {"effects": []}
    host.create_plan = create_plan
    return host, captured


def test_later_hosting_plan_preserves_existing_shared_issuer(tmp_path):
    host, captured = configured_host(tmp_path)
    host.plan("https://console.example")
    assert {"ParameterKey": "JwtIssuer", "UsePreviousValue": True} in captured["parameters"]
    assert {"ParameterKey": "UseExternalIdentity", "UsePreviousValue": True} in captured["parameters"]


def test_identity_config_cannot_override_artifacts_or_source_revision(tmp_path):
    host, _ = configured_host(tmp_path)
    path = tmp_path / "identity.json"
    path.write_text('{"UseExternalIdentity":"true","JwtIssuer":"https://shared.example","JwtAudience":"client","SourceRevision":"tampered"}')
    with pytest.raises(ValueError, match="only set declared identity parameters"):
        host.plan("https://console.example", path)


def test_pinned_inventory_refresh_can_retain_an_existing_factory(tmp_path):
    host, _ = configured_host(tmp_path)
    previous = host.stack_state
    def state(name):
        stack = previous(name)
        if not name.endswith("-artifacts"):
            stack["Outputs"] = [{"OutputKey": "ConsoleManifestBucketName", "OutputValue": "private-manifests"}]
        return stack
    host.stack_state = state
    # Stop at the next read-only preflight. The artifact-only update must
    # validate without resupplying an already deployed provider factory.
    def reached_preflight(stack):
        raise RuntimeError("reached configuration preflight")
    host.configuration_resource_bindings = reached_preflight
    path = tmp_path / "platform.json"
    digest = "a" * 64
    path.write_text(json.dumps({
        "OnboardingConfigurationBucket": "private-manifests",
        "OnboardingConfigurationKey": f"approved-platform/onboarding/{digest}.json",
        "OnboardingConfigurationVersion": "immutable-version",
        "OnboardingConfigurationSha256": digest,
    }))
    with pytest.raises(RuntimeError, match="reached configuration preflight"):
        host.plan("https://console.example", platform_config=path)


def test_digest_covers_changes_the_property_values_view_drops(tmp_path):
    """Live np: IncludePropertyValues returned 4 of 8 changes with no NextToken; the digest must cover all."""
    class Dropping(Provider):
        def describe_change_set(self, **params):
            response = super().describe_change_set(**params)
            if not params.get("IncludePropertyValues"):
                response["Changes"].append({"ResourceChange": {"Action": "Modify", "LogicalResourceId": "Key", "Replacement": "False"}})
            return response

    host = planner(tmp_path, Dropping())
    receipt = host.create_plan({"Resources": {}}, "owned-stack")
    assert [e["ResourceChange"]["LogicalResourceId"] for e in receipt["effects"]] == ["Marker", "Key"]
    assert receipt["effects_sha256"] == hosting_module.hashlib.sha256(hosting_module.canonical(receipt["effects"])).hexdigest()
