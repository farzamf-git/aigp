"""Shared issuer grants remain bound to verified client, group and resource scope."""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from aigp_console_api.auth import resolve_principal
from aigp_console_api.main import create_app


@pytest.fixture
def shared_identity(monkeypatch):
    settings = {
        "AUTH_MODE": "oidc", "IDENTITY_PROVIDER": "cognito",
        "JWT_ISSUER": "https://issuer.example/shared", "JWT_AUDIENCE": "aigp-browser",
        "REQUIRED_OAUTH_SCOPE": "aigp/console", "ISSUER_TENANT_ID": "shared-pool",
        "PROVIDER_TENANT_MAPPINGS": json.dumps({"cognito:shared-pool": "security-domain:aigp"}),
        "ROLE_ACTIONS": json.dumps({"Admin": ["build:read", "execute:approve"],
                                   "viewer": ["build:read"], "sandbox": ["execute:approve"]}),
        "GROUP_SCOPES": json.dumps({"Admin": ["application:reference"],
                                   "viewer": ["application:reference"], "sandbox": ["application:sandbox"]}),
    }
    for key, value in settings.items():
        monkeypatch.setenv("AIGP_CONSOLE_" + key, value)


def request(**overrides):
    claims = {"iss": "https://issuer.example/shared", "sub": "immutable-user",
              "token_use": "access", "client_id": "aigp-browser", "scope": "openid aigp/console",
              "cognito:groups": "[Admin]"}
    claims.update(overrides)
    return Request({"type": "http", "headers": [(b"x-aigp-scopes", b"*")],
                    "aws.event": {"requestContext": {"authorizer": {"jwt": {"claims": claims}}}}})


@pytest.mark.asyncio
async def test_existing_admin_without_custom_claims_gets_only_explicit_aigp_scope(shared_identity):
    principal = await resolve_principal(request(**{"aigp:scope_refs": ["*"], "tenant_id": "untrusted"}))
    assert principal.identity.security_domain_id == "security-domain:aigp"
    assert principal.scope_refs == frozenset({"application:reference"})
    principal.require("execute:approve", "application:reference")
    with pytest.raises(HTTPException) as denied:
        principal.require("execute:approve", "application:other")
    assert denied.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides", [
    {"iss": "https://issuer.example/other"}, {"client_id": "coa-browser"},
    {"client_id": ""}, {"scope": "openid"}, {"token_use": "id"},
])
async def test_other_app_or_issuer_and_id_tokens_cannot_receive_shared_grants(shared_identity, overrides):
    with pytest.raises(HTTPException) as denied:
        await resolve_principal(request(**overrides))
    assert denied.value.status_code == 401


@pytest.mark.asyncio
async def test_unmapped_group_has_no_permissions_or_scopes(shared_identity):
    principal = await resolve_principal(request(**{"cognito:groups": "[other-app-admin]"}))
    assert not principal.actions
    assert not principal.scope_refs


@pytest.mark.asyncio
@pytest.mark.parametrize("groups", [
    "[viewer sandbox]", "[viewer  sandbox]",
    '["viewer", "sandbox"]', ["viewer", "sandbox"],
])
async def test_multiple_groups_cannot_combine_one_roles_actions_with_another_roles_scope(shared_identity, groups):
    principal = await resolve_principal(request(**{"cognito:groups": groups}))
    assert principal.identity.roles == ("sandbox", "viewer")
    principal.require("build:read", "application:reference")
    principal.require("execute:approve", "application:sandbox")
    with pytest.raises(HTTPException) as denied:
        principal.require("execute:approve", "application:reference")
    assert denied.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("groups", [
    "[Admin viewer sandbox]", '["Admin", "viewer", "sandbox"]', ["Admin", "viewer", "sandbox"],
])
async def test_gateway_three_group_owner_retains_explicit_action_scope_bindings(shared_identity, groups):
    principal = await resolve_principal(request(**{"cognito:groups": groups}))
    assert principal.identity.roles == ("Admin", "sandbox", "viewer")
    principal.require("build:read", "application:reference")
    principal.require("execute:approve", "application:reference")
    principal.require("execute:approve", "application:sandbox")
    with pytest.raises(HTTPException) as denied:
        principal.require("build:read", "application:sandbox")
    assert denied.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("groups", [
    "[Admin", "[[Admin]]", '["Admin", 1]', '["Admin", null]', '["Admin", true]', ["Admin", 1],
])
async def test_malformed_gateway_groups_fail_closed(shared_identity, groups):
    with pytest.raises(HTTPException) as denied:
        await resolve_principal(request(**{"cognito:groups": groups}))
    assert denied.value.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("groups", [
    "[other,Admin viewer]", "[other,Admin]", '["other,Admin", "viewer"]',
    ["other,Admin", "viewer"], "['Admin' viewer]", '[Admin, "viewer" junk]',
])
async def test_literal_group_punctuation_cannot_create_admin_authority(shared_identity, groups):
    principal = await resolve_principal(request(**{"cognito:groups": groups}))
    assert "Admin" not in principal.identity.roles
    assert principal.actions.issubset({"build:read"})
    assert principal.scope_refs.issubset({"application:reference"})
    with pytest.raises(HTTPException) as denied:
        principal.require("execute:approve", "application:reference")
    assert denied.value.status_code == 403


@pytest.mark.asyncio
async def test_session_projects_action_scope_pairs_without_cross_role_escalation(shared_identity):
    principal = await resolve_principal(request(**{"cognito:groups": "[viewer sandbox]"}))
    app = create_app()
    app.dependency_overrides[resolve_principal] = lambda: principal
    response = TestClient(app).get("/v1/session")
    assert response.status_code == 200
    assert response.json()["action_scope_refs"] == {
        "build:read": ["application:reference"],
        "execute:approve": ["application:sandbox"],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, profile", [("demo", "demo"), ("production", "production"), ("unknown", "production")])
async def test_session_reports_the_hardening_profile_for_the_banner(shared_identity, monkeypatch, mode, profile):
    # Plan WP CON-2 (gap 24): the Console banner shows the active profile; unknown values fail closed to production.
    monkeypatch.setenv("AIGP_HARDENING_MODE", mode)
    principal = await resolve_principal(request(**{"cognito:groups": "[viewer]"}))
    app = create_app()
    app.dependency_overrides[resolve_principal] = lambda: principal
    assert TestClient(app).get("/v1/session").json()["hardening_profile"] == profile
