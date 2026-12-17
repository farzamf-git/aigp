"""Pinned deployment configuration remains distinct from caller identity claims."""

import hashlib
import io
import json

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import Stubber
from fastapi import HTTPException
from starlette.requests import Request

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api import authorization_configuration as config
from aigp_console_api.auth import _json_mapping, resolve_principal
from aigp_console_api.main import create_app
from aigp_console_api.state import ConsoleState

BUCKET = "private-console-manifests"
VERSION = "immutable-version-1"


def payload():
    return {
        "schema_version": config.SCHEMA_VERSION,
        "role_actions": {
            "Admin": ["build:read", "execute:approve"],
            "viewer": ["build:read"],
            "sandbox": ["execute:approve"],
        },
        "group_scopes": {
            "Admin": ["application:reference"],
            "viewer": ["application:reference"],
            "sandbox": ["application:sandbox"],
        },
    }


def encoded(value=None):
    return json.dumps(value if value is not None else payload(), sort_keys=True, separators=(",", ":")).encode()


def environment(raw):
    digest = hashlib.sha256(raw).hexdigest()
    return {
        "AIGP_CONSOLE_MANIFEST_BUCKET": BUCKET,
        config.ENV_PREFIX + "BUCKET": BUCKET,
        config.ENV_PREFIX + "KEY": f"authorization-config/{digest}.json",
        config.ENV_PREFIX + "VERSION": VERSION,
        config.ENV_PREFIX + "SHA256": digest,
    }


@shaped("s3")
class ObjectClient:
    def __init__(self, raw, **overrides):
        self.raw = raw
        self.overrides = overrides
        self.calls = []
        self.bodies = []

    def get_object(self, **kwargs):
        self.calls.append(kwargs)
        body = io.BytesIO(self.raw)
        self.bodies.append(body)
        return {"Body": body, "ContentLength": len(self.raw), "VersionId": VERSION, **self.overrides}


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for name in config.FIELDS:
        monkeypatch.delenv(config.ENV_PREFIX + name, raising=False)
    config._verified.cache_clear()
    yield
    config._verified.cache_clear()


def install(monkeypatch, raw, client):
    for key, value in environment(raw).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr("boto3.client", lambda *args, **kwargs: client)


def test_exact_versioned_object_is_bounded_verified_and_detached():
    raw = encoded()
    client = ObjectClient(raw)
    approved = config.load_authorization_configuration(environ=environment(raw), client=client)
    assert client.calls == [{"Bucket": BUCKET, "Key": environment(raw)[config.ENV_PREFIX + "KEY"], "VersionId": VERSION}]
    assert client.bodies[0].closed
    assert approved.role_actions["Admin"] == ("build:read", "execute:approve")
    with pytest.raises(TypeError):
        approved.role_actions["Admin"] = ("*",)
    projection = approved.mapping("AIGP_CONSOLE_ROLE_ACTIONS")
    projection["Admin"].append("*")
    assert "*" not in approved.mapping("AIGP_CONSOLE_ROLE_ACTIONS")["Admin"]
    assert config.load_authorization_artifact(
        ObjectClient(raw), BUCKET, environment(raw)[config.ENV_PREFIX + "KEY"],
        VERSION, environment(raw)[config.ENV_PREFIX + "SHA256"], trusted_bucket=BUCKET,
    ) == payload()


def test_real_s3_adapter_sends_only_the_approved_exact_version():
    raw = encoded()
    env = environment(raw)
    client = boto3.client("s3", region_name="us-west-2", aws_access_key_id="controlled-test",
                          aws_secret_access_key="controlled-test")
    with Stubber(client) as stub:
        stub.add_response("get_object", {
            "Body": StreamingBody(io.BytesIO(raw), len(raw)),
            "ContentLength": len(raw), "VersionId": VERSION, "ContentType": "application/json",
            "ServerSideEncryption": "aws:kms",
        }, {"Bucket": BUCKET, "Key": env[config.ENV_PREFIX + "KEY"], "VersionId": VERSION})
        approved = config.load_authorization_configuration(environ=env, client=client)
        assert approved.group_scopes["Admin"] == ("application:reference",)
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("field,value", [
    ("BUCKET", "untrusted-bucket"),
    ("KEY", "authorization-config/latest.json"),
    ("KEY", "other-prefix/" + "a" * 64 + ".json"),
    ("KEY", "authorization-config/../authorization-config/" + "a" * 64 + ".json"),
    ("VERSION", "null"),
    ("VERSION", "version\ninjected"),
    ("VERSION", "version with space"),
    ("VERSION", "a" * 1025),
    ("SHA256", "sha256:" + "a" * 64),
    ("SHA256", "A" * 64),
])
def test_invalid_or_cross_boundary_reference_never_reads(field, value):
    raw = encoded()
    env = environment(raw)
    env[config.ENV_PREFIX + field] = value
    client = ObjectClient(raw)
    with pytest.raises(RuntimeError, match="Deployed authorization"):
        config.load_authorization_configuration(environ=env, client=client)
    assert client.calls == []


@pytest.mark.parametrize("field", config.FIELDS)
def test_incomplete_reference_never_falls_back(field):
    raw = encoded()
    env = environment(raw)
    env.pop(config.ENV_PREFIX + field)
    env["AIGP_CONSOLE_ROLE_ACTIONS"] = '{"Admin":["*"]}'
    with pytest.raises(RuntimeError, match="incomplete_reference"):
        config.load_authorization_configuration(environ=env, client=ObjectClient(raw))


@pytest.mark.parametrize("overrides,reason", [
    ({"VersionId": "other-version"}, "version_mismatch"),
    ({"VersionId": None}, "version_mismatch"),
    ({"ContentLength": config.MAX_BYTES + 1}, "artifact_size"),
    ({"ContentLength": 0}, "artifact_size"),
    ({"ContentLength": True}, "artifact_size"),
    ({"ContentLength": 1}, "artifact_size"),
    ({"Body": None}, "artifact_body"),
])
def test_wrong_native_response_cannot_grant(overrides, reason):
    raw = encoded()
    client = ObjectClient(raw, **overrides)
    with pytest.raises(RuntimeError, match=reason):
        config.load_authorization_configuration(environ=environment(raw), client=client)
    if "Body" not in overrides:
        assert all(body.closed for body in client.bodies)


def test_changed_bytes_do_not_use_same_digest_or_direct_fallback(monkeypatch):
    approved = encoded()
    tampered = encoded({**payload(), "role_actions": {"Admin": ["*"]}})
    install(monkeypatch, approved, ObjectClient(tampered))
    monkeypatch.setenv("AIGP_CONSOLE_ROLE_ACTIONS", '{"Admin":["*"]}')
    with pytest.raises(RuntimeError, match="digest_mismatch"):
        _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS")


@pytest.mark.parametrize("raw,reason", [
    (b'{"schema_version":"aigp.console.authorization.v1","role_actions":{},"role_actions":{"Admin":["*"]},"group_scopes":{}}', "duplicate_key"),
    (b'{"schema_version":"aigp.console.authorization.v1","role_actions":{},"group_scopes":{},"extra":NaN}', "nonfinite_json"),
    (b"{", "artifact_json"),
    (b"\xff", "artifact_json"),
    (encoded([]), "artifact_schema"),
    (encoded({**payload(), "extra": "private-value"}), "artifact_schema"),
    (encoded({**payload(), "schema_version": "unknown"}), "artifact_schema"),
    (encoded({**payload(), "role_actions": {"Admin": "execute:approve"}}), "mapping_entry"),
    (encoded({**payload(), "role_actions": {"Admin": [True]}}), "mapping_value"),
    (encoded({**payload(), "role_actions": {"Admin": ["build:read", "build:read"]}}), "duplicate_grant"),
    (encoded({**payload(), "role_actions": {"Admin": ["execute:approve\nsecret"]}}), "action_reference"),
    (encoded({**payload(), "group_scopes": {"Admin": ["*"]}}), "explicit_scope_required"),
    (encoded({**payload(), "group_scopes": {"Admin": ["application:*"]}}), "explicit_scope_required"),
    (encoded({**payload(), "group_scopes": {"Admin": "application:reference"}}), "mapping_entry"),
])
def test_malformed_grant_documents_fail_closed(raw, reason):
    with pytest.raises(RuntimeError, match=reason) as failure:
        config.load_authorization_configuration(environ=environment(raw), client=ObjectClient(raw))
    assert "private-value" not in str(failure.value)
    assert "secret" not in str(failure.value)


def test_unavailable_object_error_does_not_echo_native_private_content():
    class MissingObject:
        def get_object(self, **_):
            raise RuntimeError("private credential and grant content")

    with pytest.raises(RuntimeError, match="artifact_unavailable") as failure:
        config.load_authorization_configuration(environ=environment(encoded()), client=MissingObject())
    assert "private credential" not in str(failure.value)


def test_startup_validates_before_state_or_service_bootstrap(monkeypatch):
    raw = encoded()
    install(monkeypatch, raw, ObjectClient(b"wrong"))
    monkeypatch.setattr("aigp_console_api.main.state_from_environment",
                        lambda: pytest.fail("State bootstrap must not happen before authorization verification"))
    with pytest.raises(RuntimeError, match="digest_mismatch"):
        create_app()


def test_startup_and_directory_share_cached_detached_verified_mapping(monkeypatch):
    raw = encoded()
    client = ObjectClient(raw)
    install(monkeypatch, raw, client)
    create_app(ConsoleState())
    assert _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS") == payload()["role_actions"]
    assert _json_mapping("AIGP_CONSOLE_GROUP_SCOPES") == payload()["group_scopes"]
    _json_mapping("AIGP_CONSOLE_GROUP_SCOPES")["Admin"].append("application:foreign")
    assert _json_mapping("AIGP_CONSOLE_GROUP_SCOPES") == payload()["group_scopes"]
    assert len(client.calls) == 1


def test_new_deployed_reference_does_not_reuse_old_grants(monkeypatch):
    original = encoded()
    client = ObjectClient(original)
    install(monkeypatch, original, client)
    assert "execute:approve" in _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS")["Admin"]
    narrowed = payload()
    narrowed["role_actions"]["Admin"] = ["build:read"]
    revised = encoded(narrowed)
    client.raw = revised
    for key, value in environment(revised).items():
        monkeypatch.setenv(key, value)
    assert _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS")["Admin"] == ["build:read"]
    assert len(client.calls) == 2
    assert client.calls[0]["Key"] != client.calls[1]["Key"]


def test_legacy_direct_environment_remains_compatible(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_ROLE_ACTIONS", '{"Admin":["build:read"]}')
    monkeypatch.setenv("AIGP_CONSOLE_GROUP_SCOPES", '{"Admin":["application:reference"]}')
    assert config.load_authorization_configuration() is None
    assert _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS") == {"Admin": ["build:read"]}
    assert _json_mapping("AIGP_CONSOLE_GROUP_SCOPES") == {"Admin": ["application:reference"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_scopes", [False, True])
async def test_compact_maps_preserve_verified_issuer_and_per_action_scope_boundaries(monkeypatch, empty_scopes):
    approved = payload()
    if empty_scopes:
        approved["group_scopes"] = {}
    raw = encoded(approved)
    client = ObjectClient(raw)
    install(monkeypatch, raw, client)
    for key, value in {
        "AUTH_MODE": "oidc", "IDENTITY_PROVIDER": "cognito",
        "JWT_ISSUER": "https://issuer.example/shared", "JWT_AUDIENCE": "aigp-browser",
        "REQUIRED_OAUTH_SCOPE": "aigp/console", "ISSUER_TENANT_ID": "shared-pool",
        "PROVIDER_TENANT_MAPPINGS": '{"cognito:shared-pool":"security-domain:aigp"}',
        "ROLE_ACTIONS": '{"viewer":["*"]}', "GROUP_SCOPES": '{"viewer":["*"]}',
    }.items():
        monkeypatch.setenv("AIGP_CONSOLE_" + key, value)
    claims = {"iss": "https://issuer.example/shared", "sub": "immutable-user",
              "token_use": "access", "client_id": "aigp-browser", "scope": "openid aigp/console",
              "cognito:groups": "[viewer sandbox]", "aigp:scope_refs": ["*"]}
    request = Request({"type": "http", "headers": [],
                       "aws.event": {"requestContext": {"authorizer": {"jwt": {"claims": claims}}}}})
    principal = await resolve_principal(request)
    assert principal.actions == frozenset({"build:read", "execute:approve"})
    if empty_scopes:
        assert principal.scope_refs == frozenset()
        assert principal.action_scope_refs == {"build:read": frozenset(), "execute:approve": frozenset()}
        with pytest.raises(HTTPException) as denied:
            principal.require("build:read", "application:reference")
        assert denied.value.status_code == 403
        assert len(client.calls) == 1
        return
    principal.require("build:read", "application:reference")
    principal.require("execute:approve", "application:sandbox")
    with pytest.raises(HTTPException) as denied:
        principal.require("execute:approve", "application:reference")
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as denied:
        principal.require("build:read", "application:sandbox")
    assert denied.value.status_code == 403
    assert len(client.calls) == 1


# --- T8.5b: a use case's grants come from its registry record ------------------------------------------------------

def _approved_sample2():
    from aigp_console_api.use_case_registry import UseCaseRecord

    return UseCaseRecord.model_validate({
        "use_case": {"id": "sample2", "use_case_ref": "use-case:sample2", "application_ref": "application:sample2",
                     "display_name": "Sample 2", "try_agent_target": "kit:dev/RuntimeTarget.Name",
                     "generator": "aigp-sample2-kit-v1",
                     "kit": {"repository": "https://github.com/example-org/s2.git", "commit": "1" * 40, "path": "kit"}},
        "environments": ["np"], "grants": {"application": ["console-builder"], "environment": ["console-operator"]},
        "reason": "onboard", "version": 1, "status": "approved", "prepared_by": "a",
        "prepared_at": "2026-12-07T00:00:00Z", "approved_by": "b"})


def test_a_new_records_scopes_apply_with_no_console_up():
    from aigp_console_api.state import ConsoleState
    from aigp_console_api.use_case_registry import RecordReader

    state, now = ConsoleState(), [0.0]
    reader = RecordReader(state, clock=lambda: now[0])
    assert reader.group_scopes() == {}
    state.use_cases["sample2"] = _approved_sample2()
    now[0] = 45.0  # the next read
    assert reader.group_scopes() == {"console-builder": ["application:sample2"],
                                     "console-operator": ["application-environment:sample2-np"]}


def test_an_unreadable_record_grants_nothing():
    from aigp_console_api.use_case_registry import RecordReader

    class Broken:
        def __init__(self):
            self.ok = True

        def values(self):
            if not self.ok:
                raise RuntimeError("DynamoDB unreachable")
            return [_approved_sample2()]

    table, now = Broken(), [0.0]
    reader = RecordReader(type("State", (), {"use_cases": table})(), clock=lambda: now[0])
    assert reader.group_scopes()
    table.ok, now[0] = False, 121.0
    assert reader.group_scopes() == {} and reader.get("use-case:sample2") is None and reader.key_arns() == frozenset()
