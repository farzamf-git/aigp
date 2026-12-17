"""Native deploy permissions must match approved immutable adapter inputs."""
import hashlib
import io
import json

import pytest

from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.test_hosting_planner import hosting_module
from apps.console.api.tests.test_platform_registration import config
from apps.console.api.tests.test_platform_temporal import document

ACCOUNT = "123456789012"
REGION = "us-west-2"
BUCKET = "approved-private-bucket"
FUNCTION = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:approved-worker:3"


@shaped("s3")
class Client:
    def __init__(self, documents):
        self.documents = documents
        self.calls = []

    def get_object(self, **request):
        self.calls.append(request)
        raw = self.documents[request["Key"]]
        return {"ContentLength": len(raw), "VersionId": "approved-version", "Body": io.BytesIO(raw)}


def references(capability, value):
    raw = json.dumps(value).encode()
    digest = hashlib.sha256(raw).hexdigest()
    key = f"approved-platform/{capability.lower()}/{digest}.json"
    return {
        capability + "Factory": f"aigp_console_api.providers.aws.platform_{capability.lower()}:configure",
        capability + "ConfigurationBucket": BUCKET,
        capability + "ConfigurationKey": key,
        capability + "ConfigurationVersion": "approved-version",
        capability + "ConfigurationSha256": digest,
    }, {key: raw}


def validate(values, client=None):
    hosting_module.validate_native_platform_bindings(values, client=client,
        account=ACCOUNT, region=REGION, manifest_bucket=BUCKET)


def onboarding():
    value = config().model_dump(mode="json")
    policy = value["profiles"][0]["allocation_policy"]
    value["lambda_runtime_bindings"] = [{
        "binding_ref": "binding:runtime", "application_ref": policy["application_ref"],
        "environment": policy["environment"], "scope_ref": policy["scope_ref"],
        "qualified_function_arn": FUNCTION, "code_sha256": "a" * 43 + "=",
        "configuration_digest": policy["platform_baseline_digest"], "owner_ref": "owner:platform",
    }]
    values, documents = references("Onboarding", value)
    values.update(SecurityDomain="security-domain:local",
                  RuntimeObservationLambdaArns=FUNCTION + "," + FUNCTION.rsplit(":", 1)[0])
    return values, Client(documents)


def test_absent_factories_and_ports_do_not_read_any_native_artifact():
    client = Client({})
    validate({}, client)
    assert client.calls == []


@pytest.mark.parametrize("capability", ["Onboarding", "Temporal"])
def test_enabled_native_factory_requires_complete_pinned_configuration(capability):
    with pytest.raises(ValueError, match="complete approved configuration"):
        validate({capability + "Factory":
                  f"aigp_console_api.providers.aws.platform_{capability.lower()}:configure"})


def test_approved_runtime_requires_version_permission_and_base_tag_permission():
    values, client = onboarding()
    validate(values, client)
    assert len(client.calls) == 1 and client.calls[0]["VersionId"] == "approved-version"
    values["RuntimeObservationLambdaArns"] = FUNCTION
    with pytest.raises(ValueError, match="qualified functions and their tag resources"):
        validate(values, client)


def test_compact_onboarding_reference_preserves_private_version_and_has_no_mixed_fallback():
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration

    values, client = onboarding()
    fields = [values["OnboardingConfiguration" + name] for name in ("Bucket", "Key", "Version", "Sha256")]
    env = {"AIGP_CONSOLE_MANIFEST_BUCKET": BUCKET,
           "AIGP_CONSOLE_ONBOARDING_CONFIGURATION": "\n".join(fields)}
    assert load_configuration(environ=env, client=client).lambda_runtime_bindings
    env["AIGP_CONSOLE_ONBOARDING_CONFIGURATION_VERSION"] = "mutable-fallback"
    with pytest.raises(RuntimeError, match="ambiguous_reference"):
        load_configuration(environ=env, client=client)
    assert len(client.calls) == 1


def test_extra_runtime_or_wrong_domain_cannot_expand_deployed_authority():
    values, client = onboarding()
    values["RuntimeObservationLambdaArns"] += f",arn:aws:lambda:{REGION}:{ACCOUNT}:function:foreign"
    with pytest.raises(ValueError, match="qualified functions"):
        validate(values, client)
    values, client = onboarding()
    values["SecurityDomain"] = "security-domain:foreign"
    with pytest.raises(ValueError, match="security domain"):
        validate(values, client)


def test_temporal_exact_profile_secrets_have_no_extra_credential_authority():
    value = document()
    values, documents = references("Temporal", value)
    arn = value["profiles"][0]["server_ca"]["secret_arn"]
    values["TemporalCredentialArns"] = arn
    client = Client(documents)
    validate(values, client)
    values["TemporalCredentialArns"] += f",arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:foreign-AbCdEf"
    with pytest.raises(ValueError, match="exact approved profile secrets"):
        validate(values, client)


def test_foreign_native_credentials_are_rejected_even_when_iam_matches_them():
    value = document()
    for field in ("server_ca", "client_certificate", "client_private_key"):
        value["profiles"][0][field] = {
            **value["profiles"][0][field],
            "secret_arn": value["profiles"][0][field]["secret_arn"].replace(ACCOUNT, "999999999999"),
        }
    values, documents = references("Temporal", value)
    values["TemporalCredentialArns"] = value["profiles"][0]["server_ca"]["secret_arn"]
    with pytest.raises(ValueError, match="different account"):
        validate(values, Client(documents))


def test_orphan_iam_port_is_rejected_without_an_approved_profile():
    with pytest.raises(ValueError, match="exact approved profile secrets"):
        validate({"TemporalCredentialArns": f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:foreign-AbCdEf"})
    with pytest.raises(ValueError, match="qualified functions"):
        validate({"RuntimeObservationLambdaArns": FUNCTION})


def test_artifact_hash_mismatch_is_rejected_before_a_plan_can_publish_assets():
    values, client = onboarding()
    client.documents[values["OnboardingConfigurationKey"]] += b" "
    with pytest.raises(RuntimeError, match="digest_mismatch"):
        validate(values, client)


def test_deploy_rechecks_pinned_platform_artifact_before_consuming_change_set(tmp_path):
    import base64

    values, client = onboarding()
    manifest = {"lambda_sha256": "a" * 64}
    client.head_object = lambda **_: {
        "ChecksumSHA256": base64.b64encode(bytes.fromhex(manifest["lambda_sha256"])).decode(),
    }
    host = object.__new__(hosting_module.Hosting)
    host.bundle, host.account, host.region, host.s3 = tmp_path, ACCOUNT, REGION, client
    host.stack = "owned-stack"
    host.check_bundle = lambda: manifest
    host.outputs = lambda: {"ConsoleManifestBucketName": BUCKET, "ConsoleUrl": "https://console.example"}
    host.stack_state = lambda name: {"StackStatus": "UPDATE_COMPLETE"}
    executed = []
    host.execute_plan = lambda receipt: executed.append(receipt)
    receipt = {"bundle": manifest, "lambda_artifact": {"bucket": "lambda", "key": "asset", "version": "exact"},
               "native_platform_parameters": values}
    (tmp_path / "hosting-receipt.json").write_text(json.dumps(receipt))
    client.documents[values["OnboardingConfigurationKey"]] += b" "
    with pytest.raises(RuntimeError, match="digest_mismatch"):
        host.deploy()
    assert executed == []
