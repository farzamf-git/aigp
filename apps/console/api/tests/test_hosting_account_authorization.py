"""Shared account provisioning consumes exact approved grants without fallback."""
import hashlib
import importlib.util
import io
import json
import stat
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("account_authorization_tool", ROOT / "apps/console/infra/tools/account.py")
account = importlib.util.module_from_spec(spec)
spec.loader.exec_module(account)
host_spec = importlib.util.spec_from_file_location("account_authorization_host", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(host_spec)
host_spec.loader.exec_module(hosting)


@pytest.fixture
def configured(tmp_path, monkeypatch):
    payload = {"schema_version": "aigp.console.authorization.v1", "role_actions": {"aigp-console-operator": ["fleet:read"]},
               "group_scopes": {"aigp-console-operator": ["application:sample", "environment:test"]}}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    digest, version = hashlib.sha256(raw).hexdigest(), "reviewed-version"
    outputs = {
        "ConsoleUrl": "https://console.example.invalid", "ConsoleIdentityRegion": "us-west-2",
        "ConsoleUserPoolId": "us-west-2_shared", "ConsoleProvisioningMode": "verified_groups",
        "ConsoleGroupPrefix": "aigp-console-", "ConsoleGroupScopeMappingsJson": "{}",
        "ConsoleManifestBucketName": "private-console-manifests",
        "ConsoleAuthorizationArtifactBucket": "private-console-manifests",
        "ConsoleAuthorizationArtifactKey": f"authorization-config/{digest}.json",
        "ConsoleAuthorizationArtifactVersion": version, "ConsoleAuthorizationArtifactSha256": digest,
    }
    calls = []

    class Client:
        returned_version = version
        returned_body = raw

        def get_caller_identity(self):
            return {"Account": "123456789012"}

        def get_object(self, **request):
            calls.append(("read", request))
            assert request == {"Bucket": "private-console-manifests", "Key": f"authorization-config/{digest}.json", "VersionId": version}
            return {"VersionId": self.returned_version, "ContentLength": len(self.returned_body), "Body": io.BytesIO(self.returned_body)}

        def admin_create_user(self, **request):
            calls.append(("create", request))
            return {"User": {"Username": "controlled-pool-username"}}

        def admin_set_user_password(self, **request):
            calls.append(("password", {"UserPoolId": request["UserPoolId"], "Username": request["Username"]}))

        def admin_add_user_to_group(self, **request):
            calls.append(("group", request))

    client = Client()

    class Session:
        def client(self, name, **kwargs):
            assert name in {"sts", "cognito-idp", "s3"}
            return client

    monkeypatch.setattr(account.boto3, "Session", lambda **kwargs: Session())
    path = tmp_path / "outputs.json"
    credentials = tmp_path / "private/credentials.json"
    return outputs, path, credentials, calls, client, payload


def provision(configured, scopes=None):
    """Run account.create against the configured fake outputs and scopes."""
    outputs, path, credentials, _, _, _ = configured
    path.write_text(json.dumps(outputs))
    account.create("123456789012", "us-west-2", path, "reader@example.invalid", "operator",
                   scopes or ["application:sample", "environment:test"], credentials)


def test_shared_account_uses_exact_private_version_when_legacy_projection_is_empty(configured):
    provision(configured)
    _, _, credentials, calls, _, _ = configured
    assert [kind for kind, _ in calls] == ["read", "create", "password", "group"]
    created = calls[1][1]
    assert created["MessageAction"] == "SUPPRESS"
    assert created["UserAttributes"] == [{"Name": "custom:provider_tenant_id", "Value": "aigp-console"},
                                         {"Name": "custom:scope_refs", "Value": "[]"},
                                         {"Name": "email", "Value": "reader@example.invalid"}]
    assert calls[-1][1]["GroupName"] == "aigp-console-operator"
    assert stat.S_IMODE(credentials.stat().st_mode) == 0o600


@pytest.mark.parametrize("rejection", ["partial", "wrong_bucket", "wrong_digest", "wrong_version", "wrong_bytes", "wrong_scopes"])
def test_invalid_compact_account_refs_never_fall_back_or_create_user(configured, rejection):
    outputs, _, credentials, calls, client, payload = configured
    # A tempting valid inline projection must not bypass a configured bad ref.
    outputs["ConsoleGroupScopeMappingsJson"] = json.dumps(payload["group_scopes"])
    if rejection == "partial":
        outputs.pop("ConsoleAuthorizationArtifactVersion")
    elif rejection == "wrong_bucket":
        outputs["ConsoleAuthorizationArtifactBucket"] = "untrusted-bucket"
    elif rejection == "wrong_digest":
        outputs["ConsoleAuthorizationArtifactSha256"] = "0" * 64
    elif rejection == "wrong_version":
        client.returned_version = "unreviewed-version"
    elif rejection == "wrong_bytes":
        client.returned_body = client.returned_body.replace(b"fleet:read", b"build:edit")
    with pytest.raises((RuntimeError, ValueError)):
        provision(configured, ["application:other"] if rejection == "wrong_scopes" else None)
    assert not any(kind in {"create", "password", "group"} for kind, _ in calls)
    assert not credentials.exists()


def test_legacy_shared_outputs_without_compact_refs_keep_exact_scope_compatibility(configured):
    outputs, _, _, calls, _, payload = configured
    for key in list(outputs):
        if key.startswith("ConsoleAuthorizationArtifact"):
            del outputs[key]
    outputs["ConsoleGroupScopeMappingsJson"] = json.dumps(payload["group_scopes"])
    provision(configured)
    assert [kind for kind, _ in calls] == ["create", "password", "group"]


def test_hosting_projects_verified_scopes_only_into_local_outputs(configured):
    outputs, _, _, calls, client, payload = configured
    host = object.__new__(hosting.Hosting)
    host.stack, host.s3 = "controlled-stack", client
    host.stack_state = lambda name: {"Outputs": [{"OutputKey": key, "OutputValue": value} for key, value in outputs.items()]}
    projected = host.outputs()
    assert json.loads(projected["ConsoleGroupScopeMappingsJson"]) == payload["group_scopes"]
    assert outputs["ConsoleGroupScopeMappingsJson"] == "{}"
    assert [kind for kind, _ in calls] == ["read"]
    client.returned_version = "unreviewed-version"
    with pytest.raises(RuntimeError, match="version_mismatch"):
        host.outputs()


REQUIRED = ["--account", "1", "--outputs", "o.json", "--username", "u", "--scope", "s", "--credentials", "c.json"]


def test_the_group_is_required_and_only_a_roles_json_group():
    # the observer group was deleted on 12 Dec; a default would put an account in a group that no longer exists
    assert account.groups() == ["admin", "builder", "identity-admin", "operator", "superuser"]
    assert account.parse([*REQUIRED, "--group", "operator"]).group == "operator"
    for extra in ([], ["--group", "observer"]):
        with pytest.raises(SystemExit):
            account.parse([*REQUIRED, *extra])
