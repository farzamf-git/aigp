"""Admin routes (plan WP CON-3) against a fake Cognito and a fake Parameter Store: no network."""
from __future__ import annotations

import json
import re

import pytest
from botocore.exceptions import ClientError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.admin_routes import GroupRefused, admin_router
from aigp_console_api.providers.aws.admin_identity import (
    CognitoIdentityAdmin,
    ParameterStoreSettings,
)

ROLE_ACTIONS = {"console-identity-admin": ["identity:read", "identity:manage", "settings:read", "settings:manage"],
                "console-builder": ["build:read"]}


def test_guard(name):
    # Stand-in for the G6a guard (identity_prefix_guard.assert_managed_group).
    if not re.fullmatch(r"(console|spoke)-[a-z0-9-]+", name):
        raise GroupRefused(name)
    return name


test_guard.__test__ = False


def error(code):
    """A ClientError with the given error code."""
    return ClientError({"Error": {"Code": code}}, "op")


class FakeCognito:
    """Records every call, so a refused request can be shown to have made none."""

    def __init__(self):
        self.calls = []
        self.groups = {"console-identity-admin": {"admin@example.com"}, "console-builder": {"bo@example.com"},
                       "spoke-payments": set(), "finops-admins": {"fin@example.com"}}
        self.users = {"admin@example.com": "CONFIRMED", "bo@example.com": "CONFIRMED", "fin@example.com": "CONFIRMED"}
        self.disabled = set()

    def __getattr__(self, name):
        def call(**kwargs):
            self.calls.append((name, kwargs))
            return getattr(self, "_" + name)(**kwargs)
        return call

    def _row(self, username):
        return {"Username": username, "UserStatus": self.users[username], "Enabled": username not in self.disabled,
                "Attributes": [{"Name": "email", "Value": username}, {"Name": "sub", "Value": "sub-" + username}]}

    def _list_groups(self, **_):
        return {"Groups": [{"GroupName": name} for name in self.groups]}

    def _list_users_in_group(self, GroupName, **_):
        return {"Users": [self._row(name) for name in sorted(self.groups[GroupName])]}

    def _admin_get_user(self, Username, **_):
        if Username not in self.users:
            raise error("UserNotFoundException")
        row = self._row(Username)
        return {**row, "UserAttributes": row.pop("Attributes")}

    def _admin_list_groups_for_user(self, Username, **_):
        return {"Groups": [{"GroupName": name} for name, members in self.groups.items() if Username in members]}

    def _admin_create_user(self, Username, **_):
        self.users.setdefault(Username, "FORCE_CHANGE_PASSWORD")
        return {"User": self._row(Username)}

    def _admin_add_user_to_group(self, Username, GroupName, **_):
        if GroupName not in self.groups:
            raise error("ResourceNotFoundException")
        self.groups[GroupName].add(Username)

    def _admin_remove_user_from_group(self, Username, GroupName, **_):
        self.groups[GroupName].discard(Username)

    def _admin_user_global_sign_out(self, **_):
        return {}


@shaped("ssm")
class FakeSsm:
    """Fake SSM parameter that keeps every written version."""
    def __init__(self):
        self.versions = []

    def get_parameter(self, Name):
        """Return the latest version, or raise ParameterNotFound."""
        if not self.versions:
            raise error("ParameterNotFound")
        return {"Parameter": {"Value": self.versions[-1], "Version": len(self.versions)}}

    def put_parameter(self, Name, Value, Type, Overwrite):
        """Append a new String version and return its number."""
        assert Type == "String" and Overwrite
        self.versions.append(Value)
        return {"Version": len(self.versions)}

    def get_parameter_history(self, Name, MaxResults):
        """Return the last MaxResults versions."""
        return {"Parameters": [{"Value": value} for value in self.versions[-MaxResults:]]}


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_ROLE_ACTIONS", json.dumps(ROLE_ACTIONS))
    cognito, ssm = FakeCognito(), FakeSsm()
    app = FastAPI()
    app.include_router(admin_router(CognitoIdentityAdmin(client=cognito, region="us-west-2", user_pool_id="us-west-2_x"),
                                    ParameterStoreSettings(client=ssm, name="/aigp/np/console/settings"), test_guard))
    return TestClient(app), cognito, ssm


ADMIN = {"X-AIGP-Actions": "identity:read,identity:manage,settings:read,settings:manage", "X-AIGP-Subject": "actor:admin"}
SETTINGS = {"settings": {"retention": {"archive_unused_after_days": 30, "keep_evidence_days": 365},
                         "branding": {"console_title": "AIGP", "accent_colour": "#0972d3"}}}


def test_lists_only_console_and_spoke_groups_and_their_users(world):
    client, cognito, _ = world
    body = client.get("/v1/admin/users", headers=ADMIN).json()
    assert [group["name"] for group in body["groups"]] == ["console-builder", "console-identity-admin", "spoke-payments"]
    assert "fin@example.com" not in {user["username"] for user in body["users"]}
    assert not any(kwargs.get("GroupName") == "finops-admins" for _, kwargs in cognito.calls)


@pytest.mark.parametrize("request_", [
    ("POST", "/v1/admin/users", {"email": "new@example.com", "group": "finops-admins"}),
    ("PUT", "/v1/admin/users/bo@example.com/groups", {"add": ["finops-admins"]}),
    ("PUT", "/v1/admin/users/bo@example.com/groups", {"remove": ["coa-admins"]}),
])
def test_group_outside_console_and_spoke_is_refused_before_any_cognito_call(world, request_):
    client, cognito, _ = world
    method, path, body = request_
    assert client.request(method, path, json=body, headers=ADMIN).status_code == 403
    assert cognito.calls == []


def test_another_demos_user_is_never_changed(world):
    client, cognito, _ = world
    response = client.put("/v1/admin/users/fin@example.com/groups", json={"add": ["console-builder"]}, headers=ADMIN)
    assert response.status_code == 403
    assert not any(name.startswith(("admin_add", "admin_remove", "admin_user_global")) for name, _ in cognito.calls)


def test_create_user_sends_then_resends_the_invitation(world):
    client, cognito, _ = world
    first = client.post("/v1/admin/users", json={"email": "New@example.com", "group": "console-builder"}, headers=ADMIN)
    assert first.status_code == 201 and first.json()["invitation"] == "sent"
    assert first.json()["user"]["status"] == "FORCE_CHANGE_PASSWORD"
    again = client.post("/v1/admin/users", json={"email": "new@example.com", "group": "console-builder"}, headers=ADMIN)
    assert again.json()["invitation"] == "resent"
    assert [kwargs.get("MessageAction") for name, kwargs in cognito.calls if name == "admin_create_user"] == [None, "RESEND"]
    created = [kwargs["UserAttributes"] for name, kwargs in cognito.calls if name == "admin_create_user"][0]
    assert {"Name": "custom:provider_tenant_id", "Value": "aigp-console"} in created
    assert {"Name": "custom:scope_refs", "Value": "[]"} in created
    signed_in = client.post("/v1/admin/users", json={"email": "bo@example.com", "group": "console-builder"}, headers=ADMIN)
    assert signed_in.status_code == 409


def test_admin_cannot_create_spokes(world):
    client, cognito, _ = world
    response = client.put("/v1/admin/users/bo@example.com/groups", json={"add": ["spoke-new"]}, headers=ADMIN)
    assert response.status_code == 404 and "Controller" in response.json()["detail"]
    assert not any("group" in name and "user" not in name for name, _ in cognito.calls if name != "list_groups")
    assert "spoke-new" not in cognito.groups


def test_membership_change_revokes_tokens(world):
    client, cognito, _ = world
    response = client.put("/v1/admin/users/bo@example.com/groups",
                          json={"add": ["spoke-payments"], "remove": ["console-builder"]}, headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json() == {"user": {"username": "bo@example.com", "email": "bo@example.com", "status": "CONFIRMED",
                                        "enabled": True, "groups": ["spoke-payments"]}, "tokens_revoked": True}
    assert ("admin_user_global_sign_out", {"UserPoolId": "us-west-2_x", "Username": "bo@example.com"}) in cognito.calls


def hosted(monkeypatch, client, username):
    """Hosted mode with verified Gateway claims for ``username``; the token itself is never re-checked here."""
    from aigp_console_api import auth
    from aigp_console_api.auth import ConsolePrincipal, DevelopmentPrincipalResolver

    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "hosted")
    monkeypatch.setattr("aigp_console_api.admin_routes._gateway_claims",
                        lambda request: {"username": username, "sub": "sub-" + username})

    async def principal(subject="actor:admin", actions="identity:read,identity:manage,settings:read,settings:manage",
                        scopes="*") -> ConsolePrincipal:
        return await DevelopmentPrincipalResolver()(subject=subject, actions=actions, scopes=scopes)

    client.app.dependency_overrides[auth.resolve_principal] = principal


def test_next_mutating_call_re_resolves_groups(world, monkeypatch):
    client, cognito, _ = world
    hosted(monkeypatch, client, "admin@example.com")
    assert client.put("/v1/admin/users/bo@example.com/groups", json={"add": ["spoke-payments"]}).status_code == 200
    # The Admin is removed from the group; the access token issued before still carries identity:manage.
    cognito.groups["console-identity-admin"].discard("admin@example.com")
    cognito.groups["console-builder"].add("admin@example.com")
    refused = client.put("/v1/admin/users/bo@example.com/groups", json={"remove": ["spoke-payments"]})
    assert refused.status_code == 403 and "membership changed" in refused.json()["detail"]
    assert "bo@example.com" in cognito.groups["spoke-payments"]


def test_settings_write_a_version_with_an_audit_record_and_refuse_a_stale_save(world):
    client, _, ssm = world
    empty = client.get("/v1/admin/settings", headers=ADMIN).json()
    assert empty["settings"] is None and empty["version"] == 0 and empty["profile_name"] in {"demo", "production"}
    saved = client.put("/v1/admin/settings", json={**SETTINGS, "expected_version": 0}, headers=ADMIN).json()
    assert saved["version"] == 1 and saved["settings"] == SETTINGS["settings"]
    assert saved["history"][0]["actor_ref"] == "actor:admin" and saved["history"][0]["version"] == 1
    assert "onboarding_window_hours" in saved["profile"]
    stale = client.put("/v1/admin/settings", json={**SETTINGS, "expected_version": 0}, headers=ADMIN)
    assert stale.status_code == 409 and len(ssm.versions) == 1


def test_settings_profile_values_are_not_writable(world):
    client, _, _ = world
    response = client.put("/v1/admin/settings", json={**SETTINGS, "expected_version": 0,
                                                       "profile": {"iam_analysis": "report"}}, headers=ADMIN)
    assert response.status_code == 422


def test_identity_providers_cognito_now_others_to_be_implemented(world):
    client, _, _ = world
    rows = client.get("/v1/admin/identity-providers", headers=ADMIN).json()
    assert rows[0] == {"kind": "cognito", "label": "Amazon Cognito user pool", "status": "implemented",
                       "pool_id": "us-west-2_x", "region": "us-west-2"}
    assert {row["status"] for row in rows[1:]} == {"to be implemented"}


def test_reads_need_their_action(world):
    client, _, _ = world
    builder = {"X-AIGP-Actions": "build:read"}
    assert client.get("/v1/admin/users", headers=builder).status_code == 403
    assert client.get("/v1/admin/settings", headers=builder).status_code == 403


def test_unconfigured_console_answers_503(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    app = FastAPI()
    app.include_router(admin_router(None, None, test_guard))
    client = TestClient(app)
    assert client.get("/v1/admin/users", headers=ADMIN).status_code == 503
    assert client.get("/v1/admin/settings", headers=ADMIN).status_code == 503


# --- T8.5: the use-case registry, two-person, versioned, record and scopes in one transaction ---------------------

def _registry(monkeypatch):
    from aigp_console_api.state import ConsoleState

    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    state = ConsoleState()
    app = FastAPI()
    app.include_router(admin_router(None, None, test_guard, state=state))
    return TestClient(app), state


def _admin(name):
    return {"X-AIGP-Actions": "control:read,control:draft,control:activate", "X-AIGP-Subject": name}


def _body(reason="onboard sample2", display="Sample 2"):
    return {"use_case": {"id": "sample2", "use_case_ref": "use-case:sample2", "application_ref": "application:sample2",
                         "display_name": display, "try_agent_target": "kit:dev/RuntimeTarget.Name",
                         "generator": "aigp-sample2-kit-v1",
                         "kit": {"repository": "https://github.com/example-org/sample2-agent.git", "commit": "1" * 40,
                                 "path": "kit"}},
            "environments": ["np"], "grants": {"application": ["console-builder"], "environment": ["console-operator"]},
            "reason": reason}


def test_two_admins_register_a_use_case_and_the_preparer_cannot_approve(monkeypatch):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "production")  # two approvers
    client, state = _registry(monkeypatch)
    assert client.post("/v1/admin/use-cases", json=_body(), headers=_admin("actor:a")).status_code == 201
    assert "sample2" not in state.use_cases  # a draft grants nothing
    refused = client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:a"))
    assert refused.status_code == 403 and "sample2" not in state.use_cases
    approved = client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:b")).json()
    assert (approved["status"], approved["prepared_by"], approved["approved_by"]) == ("approved", "actor:a", "actor:b")
    assert approved["approval_note"] is None
    assert state.use_cases["sample2"].version == 1
    assert state.scopes["application-environment:sample2-np"].parent_ref == "application:sample2"


def test_in_the_demo_profile_one_admin_approves_their_own_version_and_it_is_recorded(monkeypatch):
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")  # one approver (owner 2026-12-07)
    client, state = _registry(monkeypatch)
    client.post("/v1/admin/use-cases", json=_body(), headers=_admin("actor:a"))
    approved = client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:a")).json()
    assert (approved["status"], approved["approved_by"], approved["approval_note"]) == (
        "approved", "actor:a", "single-approver (demo)")
    assert state.use_cases["sample2"].approval_note == "single-approver (demo)"


def test_an_unreadable_approver_setting_means_two(monkeypatch):
    from aigp_console_api import use_case_registry

    def unreadable():
        raise RuntimeError("no hardening.toml")

    monkeypatch.setattr(use_case_registry, "hardening_profile", unreadable)
    assert use_case_registry.required_approvers() == 2
    monkeypatch.setattr(use_case_registry, "hardening_profile", lambda: ("demo", {"use_case_approvers": True}))
    assert use_case_registry.required_approvers() == 2


def test_record_and_scopes_are_written_in_one_transaction(monkeypatch):
    from aigp_console_api.contracts import ScopeRef

    client, state = _registry(monkeypatch)
    state.scopes["application:sample2"] = ScopeRef(scope_type="application", safe_ref="application:sample2",
                                                   display_name="Someone else", security_domain_ref="security-domain:local")
    client.post("/v1/admin/use-cases", json=_body(), headers=_admin("actor:a"))
    assert client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:b")).status_code == 409
    assert "sample2" not in state.use_cases and "application-environment:sample2-np" not in state.scopes
    assert state.use_case_versions["sample2@000001"].status == "pending"


def test_a_new_version_keeps_the_old_one_with_who_and_why(monkeypatch):
    client, state = _registry(monkeypatch)
    client.post("/v1/admin/use-cases", json=_body(), headers=_admin("actor:a"))
    client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:b"))
    client.post("/v1/admin/use-cases", json=_body("raise the pin", "Sample 2"), headers=_admin("actor:b"))
    client.post("/v1/admin/use-cases/sample2/versions/2/approve", headers=_admin("actor:a"))
    history = client.get("/v1/admin/use-cases", headers=_admin("actor:c")).json()
    assert [(item["version"], item["reason"], item["prepared_by"]) for item in history] == [
        (1, "onboard sample2", "actor:a"), (2, "raise the pin", "actor:b")]
    assert state.use_cases["sample2"].version == 2


# --- T8.13: an approved record starts the provisioning flow; the Controller approves the exact change-set digest ---

class _Flow:
    def __init__(self):
        self.started, self.resumed, self.ended = {}, [], {}

    def start(self, name, payload):
        self.started.setdefault(name, payload)  # a deterministic name: a retry is the same execution
        return f"arn:aws:states:us-west-2:111122223333:execution:ProvisioningFlow:{name}"

    def status(self, arn):
        return self.ended.get(arn.rsplit(":", 1)[1], "RUNNING")

    def resume(self, token, output):
        self.resumed.append((token, output))


def _provisioning(monkeypatch):
    from aigp_console_api.state import ConsoleState

    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_HARDENING_MODE", "production")
    state, flow = ConsoleState(), _Flow()
    app = FastAPI()
    app.include_router(admin_router(None, None, test_guard, state=state, provisioning=flow))
    return TestClient(app), state, flow


PREFIXES = {"resource_prefixes": {"dev": "sampledev"}}


def test_an_approved_record_version_starts_one_provisioning_execution(monkeypatch):
    client, _state, flow = _provisioning(monkeypatch)
    client.post("/v1/admin/use-cases", json={**_body(), **PREFIXES}, headers=_admin("actor:a"))
    assert flow.started == {}  # a draft provisions nothing
    client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:b"))
    assert flow.started == {"uc-sample2-v1": {"use_case_id": "sample2", "version": 1}}
    retry = client.post("/v1/admin/use-cases/sample2/versions/1/provision", headers=_admin("actor:b"))
    assert retry.status_code == 200 and len(flow.started) == 1
    assert client.post("/v1/admin/use-cases/sample2/versions/2/provision", headers=_admin("actor:b")).status_code == 404


def test_a_failed_version_is_retried_as_the_next_attempt_and_a_lost_response_is_the_same_attempt(monkeypatch):
    client, _state, flow = _provisioning(monkeypatch)
    client.post("/v1/admin/use-cases", json={**_body(), **PREFIXES}, headers=_admin("actor:a"))
    client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:b"))
    flow.ended["uc-sample2-v1"] = "FAILED"
    for _ in range(2):  # the second call is a lost-response retry of attempt 2: no third execution
        retry = client.post("/v1/admin/use-cases/sample2/versions/1/provision", headers=_admin("actor:b"))
        assert retry.status_code == 200 and retry.json()["execution_arn"].endswith(":uc-sample2-v1-a2")
    assert flow.started["uc-sample2-v1-a2"] == {"use_case_id": "sample2", "version": 1, "attempt": 2}
    assert len(flow.started) == 2


def test_a_record_with_no_stage_prefixes_stays_on_its_stacks_and_starts_no_execution(monkeypatch, caplog):
    client, _state, flow = _provisioning(monkeypatch)
    client.post("/v1/admin/use-cases", json=_body(), headers=_admin("actor:a"))
    with caplog.at_level("INFO"):
        assert client.post("/v1/admin/use-cases/sample2/versions/1/approve", headers=_admin("actor:b")).status_code == 200
    assert flow.started == {}
    assert any(item.msg == "admin.use_case.provisioning_skipped" for item in caplog.records)


def test_the_controller_sees_the_change_set_and_only_its_exact_digest_resumes_the_flow(monkeypatch):
    from aigp_console_api.onboarding.provisioning_lambda import plan_digest
    from aigp_console_api.use_case_registry import BindingPlan

    client, state, flow = _provisioning(monkeypatch)
    change_set = {"StackName": "aigp-uc-sample2", "Parameters": [{"ParameterKey": "UseCaseRef",
                                                                 "ParameterValue": "use-case:sample2"}],
                  "Tags": [{"Key": "aigp:environment", "Value": "np"}], "Changes": [{"ResourceChange": {"Action": "Add"}}]}
    digest = plan_digest(change_set, "c" * 64)
    state.binding_plans["sample2"] = BindingPlan(
        use_case_id="sample2", version=1, change_set_id="cs-1", digest=digest, stack_name=change_set["StackName"],
        parameters=tuple(change_set["Parameters"]), tags=tuple(change_set["Tags"]), template_sha256="c" * 64,
        changes=tuple(change_set["Changes"]), task_token="token-1")
    shown = client.get("/v1/admin/use-cases/sample2/binding-plan", headers=_admin("actor:c")).json()
    # the Controller sees every value the digest covers: recomputing it from the view alone gives the view's digest
    assert plan_digest({"StackName": shown["stack_name"], "Parameters": shown["parameters"], "Tags": shown["tags"],
                        "Changes": shown["changes"]}, shown["template_sha256"]) == shown["digest"] == digest
    assert "task_token" not in shown
    wrong = client.post("/v1/admin/use-cases/sample2/binding-plan/approve", json={"digest": "sha256:" + "b" * 64},
                        headers=_admin("actor:c"))
    assert wrong.status_code == 409 and flow.resumed == []
    assert client.post("/v1/admin/use-cases/sample2/binding-plan/approve", json={"digest": digest},
                       headers=_admin("actor:c")).status_code == 200
    assert flow.resumed == [("token-1", {"digest": digest, "approved_by": "actor:c"})]


# --- 12 Dec: the Controller deletes a dropped use case (every version), fail closed --------------------------------

class _Probe:
    def __init__(self, live=()):
        self.live_names, self.seen = tuple(live), []

    def live(self, records):
        self.seen.append(tuple(item.version for item in records))
        return self.live_names


def _deletable(monkeypatch, probe):
    from aigp_console_api.state import ConsoleState

    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    monkeypatch.setenv("AIGP_CONSOLE_DEMO_USE_CASE", "probe")
    state = ConsoleState()
    app = FastAPI()
    app.include_router(admin_router(None, None, test_guard, state=state, live_resources=probe))
    client = TestClient(app)
    for version, reason in ((1, "first"), (2, "second")):
        assert client.post("/v1/admin/use-cases", json=_body(reason), headers=_admin("actor:a")).status_code == 201
        assert client.post(f"/v1/admin/use-cases/sample2/versions/{version}/approve",
                           headers=_admin("actor:a")).status_code == 200
    return client, state


def test_a_use_case_with_live_resources_is_refused_and_names_them(monkeypatch):
    client, state = _deletable(monkeypatch, _Probe(["stack aigp-np-uc-sample2"]))
    from aigp_console_api.contracts import WorkerDocument
    state.hookups["hookup:1"] = WorkerDocument(document_ref="hookup:1", attributes={"use_case_ref": "use-case:sample2"})
    refused = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert refused.status_code == 409
    assert refused.json()["detail"]["resources"] == ["hookups hookup:1", "stack aigp-np-uc-sample2"]
    assert len(state.use_case_versions) == 2 and "sample2" in state.use_cases and not state.use_case_deletions


def test_delete_removes_every_version_and_keeps_an_append_only_receipt(monkeypatch):
    from aigp_console_api.use_case_registry import RecordReader

    probe = _Probe()
    client, state = _deletable(monkeypatch, probe)
    reader = RecordReader(state)
    assert [item.use_case.id for item in reader.records()] == ["sample2"]
    assert client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"},
                       headers={"X-AIGP-Actions": "control:read,control:draft",
                                "X-AIGP-Subject": "actor:b"}).status_code == 403  # Controller only
    assert client.post("/v1/admin/use-cases/sample2/delete", json={}, headers=_admin("actor:a")).status_code == 422
    done = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["versions"], body["reason"], body["deleted_by"]) == ([1, 2], "dropped", "actor:a")
    assert probe.seen == [(1, 2)]
    assert not state.use_case_versions and "sample2" not in state.use_cases
    receipts = sorted(state.use_case_deletions.items())
    assert [(item.use_case_id, item.status) for _, item in receipts] == [("sample2", "started"), ("sample2", "completed")]
    assert receipts[1][0] == receipts[0][0] + "#completed" and body["status"] == "completed"
    assert body["deleted"] == ["use_cases sample2", "use_case_versions sample2@000001", "use_case_versions sample2@000002"]
    # Hook-up, provisioning and the registry gate read approved records only: the deleted use case is refused.
    assert RecordReader(state).records() == ()
    assert client.post("/v1/admin/use-cases/sample2/versions/2/provision", headers=_admin("actor:a")).status_code == 404
    again = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert again.status_code == 404 and len(state.use_case_deletions) == 2


def test_the_demo_use_case_and_an_unconfigured_console_are_refused(monkeypatch):
    client, state = _deletable(monkeypatch, _Probe())
    monkeypatch.setenv("AIGP_CONSOLE_DEMO_USE_CASE", "sample2")  # the protected id is config, not code
    refused = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert refused.status_code == 409 and "demo use case" in refused.json()["detail"]
    monkeypatch.setenv("AIGP_CONSOLE_DEMO_USE_CASE", "")
    assert client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "x"},
                       headers=_admin("actor:a")).status_code == 503
    assert len(state.use_case_versions) == 2 and not state.use_case_deletions


class _PlanTable:
    """The state table's binding_plans partition as DynamoDB holds it: raw documents, parsed only on read."""

    def __init__(self, documents):
        self.items = {key: {"pk": "binding_plans", "sk": key, "document": doc} for key, doc in documents.items()}

    def get_item(self, Key, ConsistentRead):
        return {"Item": self.items[Key["sk"]]} if Key["sk"] in self.items else {}

    def query(self, **kwargs):
        return {"Items": [{"sk": key} for key in self.items]}

    def delete_item(self, Key):
        self.items.pop(Key["sk"], None)


# The 8 Dec shape of np uc2's and uc3's binding plans: no stack_name, parameters, tags or changes.
_OLD_PLAN = json.dumps({"use_case_id": "sample2", "version": 1, "change_set_id": "arn:cs", "digest": "sha256:" + "a" * 64,
                        "template_sha256": "x", "task_token": "t"})


def _old_plans(state):
    from aigp_console_api.providers.aws.state import DynamoModelMap
    from aigp_console_api.use_case_registry import BindingPlan

    table = _PlanTable({"sample2": _OLD_PLAN, "other": _OLD_PLAN.replace("sample2", "other")})
    state.binding_plans = DynamoModelMap(table, kind="binding_plans", model=BindingPlan)
    return table


def test_an_old_shape_binding_plan_with_its_stack_gone_is_deleted_with_the_use_case(monkeypatch):
    client, state = _deletable(monkeypatch, _Probe())
    table = _old_plans(state)
    done = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert done.status_code == 200, done.text
    assert done.json()["removed"] == ["binding plan sample2"] and done.json()["deleted"][-1] == "binding_plans sample2"
    assert set(table.items) == {"other"} and not state.use_case_versions  # another use case's plan is untouched


def test_an_old_shape_binding_plan_with_its_stack_live_is_refused(monkeypatch):
    client, state = _deletable(monkeypatch, _Probe(["stack aigp-np-uc-sample2"]))
    table = _old_plans(state)
    refused = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert refused.status_code == 409
    assert refused.json()["detail"]["resources"] == ["binding plan sample2", "stack aigp-np-uc-sample2"]
    assert set(table.items) == {"sample2", "other"} and len(state.use_case_versions) == 2
    assert not state.use_case_deletions


def test_a_delete_that_stops_part_way_says_so_in_an_appended_failed_receipt(monkeypatch):
    client, state = _deletable(monkeypatch, _Probe())

    class _Denied(dict):
        def __delitem__(self, key):
            raise RuntimeError("AccessDeniedException")  # e.g. no DeleteItem on use-case-versions

    state.use_case_versions = _Denied(state.use_case_versions)
    stopped = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert stopped.status_code == 503
    assert stopped.json()["detail"]["deleted"] == ["use_cases sample2"]
    receipts = sorted(state.use_case_deletions.values(), key=lambda item: item.status)
    assert [item.status for item in receipts] == ["failed", "started"]
    assert receipts[0].failed_step == "use_case_versions sample2@000001" and receipts[0].deleted == ("use_cases sample2",)
    assert len(state.use_case_versions) == 2 and "sample2" not in state.use_cases


def test_without_a_live_resource_check_nothing_is_deleted(monkeypatch):
    client, state = _deletable(monkeypatch, None)
    refused = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert refused.status_code == 503 and len(state.use_case_versions) == 2


class _AwsError(Exception):
    def __init__(self, code, message=""):
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": message}}


class _Cfn:
    def __init__(self, error=None):
        self.error, self.names = error, []

    def describe_stacks(self, StackName):
        self.names.append(StackName)
        if self.error:
            raise self.error
        return {"Stacks": [{"StackName": StackName}]}


class _Iam:
    def __init__(self, live=(), error=None):
        self.live_names, self.error = set(live), error

    def get_role(self, RoleName):
        if self.error:
            raise self.error
        if RoleName not in self.live_names:
            raise _AwsError("NoSuchEntity", f"The role with name {RoleName} cannot be found.")
        return {"Role": {"RoleName": RoleName}}


def test_the_aws_live_check_reports_what_exists_and_refuses_on_any_other_error(monkeypatch):
    from aigp_console_api.providers.aws.use_case_resources import AwsUseCaseResources

    gone = _AwsError("ValidationError", "Stack with id aigp-np-uc-sample2 does not exist")
    client, state = _deletable(monkeypatch, AwsUseCaseResources(_Cfn(), _Iam()))
    records = tuple(item.model_copy(update={"resource_prefixes": {"dev": "smp"}}) for item in
                    state.use_case_versions.values())
    assert AwsUseCaseResources(_Cfn(), _Iam()).live(records) == ("stack aigp-np-uc-sample2",)
    assert AwsUseCaseResources(_Cfn(gone), _Iam()).live(records) == ()
    assert AwsUseCaseResources(_Cfn(gone), _Iam(["aigp-np-stage-sample2-dev"])).live(records) == (
        "stage role aigp-np-stage-sample2-dev",)
    for cfn, iam in ((_Cfn(_AwsError("AccessDenied")), _Iam()), (_Cfn(_AwsError("ValidationError", "bad name")), _Iam()),
                     (_Cfn(gone), _Iam(error=_AwsError("AccessDenied")))):
        with pytest.raises(_AwsError):  # AccessDenied or any other answer is unknown: refuse
            AwsUseCaseResources(cfn, iam).live(records)
    refused = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert refused.status_code == 409 and refused.json()["detail"]["resources"] == ["stack aigp-np-uc-sample2"]
    denied = AwsUseCaseResources(_Cfn(_AwsError("AccessDenied")), _Iam())
    client, state = _deletable(monkeypatch, denied)
    unknown = client.post("/v1/admin/use-cases/sample2/delete", json={"reason": "dropped"}, headers=_admin("actor:a"))
    assert unknown.status_code == 503 and len(state.use_case_versions) == 2 and not state.use_case_deletions


def _enabled(client, username, enabled, headers=ADMIN):
    return client.put(f"/v1/admin/users/{username}/enabled", json={"enabled": enabled, "reason": "left the team"},
                      headers=headers)


def _writes(cognito):
    return [name for name, _ in cognito.calls if not name.startswith(("admin_get", "admin_list", "list_"))]


def test_disable_and_enable_return_the_owner_commands_with_no_cognito_write_and_audit_each_call(world, caplog):
    client, cognito, _ = world
    with caplog.at_level("INFO", logger="aigp_console_api.admin_routes"):
        off = _enabled(client, "bo@example.com", False)
        assert off.status_code == 200, off.text
        pool = "us-west-2_x"  # the fixture pool; its Region prefix is the --region value
        target = f"--region {pool.split('_')[0]} --user-pool-id {pool} --username bo@example.com"
        assert off.json()["executor"] == "owner" and off.json()["commands"] == [
            f"aws cognito-idp admin-disable-user {target}", f"aws cognito-idp admin-user-global-sign-out {target}"]
        on = _enabled(client, "bo@example.com", True)
        assert on.json()["commands"] == [f"aws cognito-idp admin-enable-user {target}"]
    assert _writes(cognito) == [] and "bo@example.com" not in cognito.disabled
    audits = [record for record in caplog.records if record.message == "admin.user.enabled"]
    assert [(item.outcome, item.enabled, item.reason) for item in audits] == [
        ("owner-step", False, "left the team"), ("owner-step", True, "left the team")]
    assert all(item.actor_ref == "actor:admin" and "bo@" not in item.target_ref for item in audits)


def test_the_username_is_shell_quoted_in_the_command(world):
    client, cognito, _ = world
    cognito.groups["console-builder"].add("o'brien@example.com")
    cognito.users["o'brien@example.com"] = "CONFIRMED"
    command, _signout = _enabled(client, "o'brien@example.com", False).json()["commands"]
    assert command.endswith("""--username 'o'"'"'brien@example.com'""")


def test_disable_refuses_other_demos_and_spoke_only_users(world, caplog):
    client, cognito, _ = world
    cognito.groups["spoke-payments"].add("sp@example.com")
    cognito.users["sp@example.com"] = "CONFIRMED"
    with caplog.at_level("INFO", logger="aigp_console_api.admin_routes"):
        assert _enabled(client, "fin@example.com", False).status_code == 403  # finops-admins: another demo's user
        assert _enabled(client, "sp@example.com", False).status_code == 403  # no console-* group
        assert _enabled(client, "nobody@example.com", False).status_code == 404
    assert _writes(cognito) == []
    assert [item.outcome for item in caplog.records if item.message == "admin.user.enabled"] == ["refused"] * 3


def test_disable_refuses_the_caller_and_the_last_super_user(world, monkeypatch):
    client, cognito, _ = world
    cognito.groups["console-superuser"] = {"admin@example.com"}
    hosted(monkeypatch, client, "admin@example.com")
    monkeypatch.setenv("AIGP_CONSOLE_ROLE_ACTIONS", json.dumps({**ROLE_ACTIONS, "console-superuser": ["identity:manage"]}))
    myself = _enabled(client, "admin@example.com", False, headers={})
    assert myself.status_code == 409 and "your own user" in myself.json()["detail"]
    cognito.groups["console-superuser"] = {"bo@example.com"}
    last = _enabled(client, "bo@example.com", False, headers={})
    assert last.status_code == 409 and "last enabled Super user" in last.json()["detail"]
    cognito.groups["console-superuser"].add("su2@example.com")
    cognito.users["su2@example.com"] = "CONFIRMED"
    cognito.disabled.add("su2@example.com")  # a disabled Super user does not count
    assert _enabled(client, "bo@example.com", False, headers={}).status_code == 409
    cognito.disabled.discard("su2@example.com")
    assert _enabled(client, "bo@example.com", False, headers={}).status_code == 200
    assert _writes(cognito) == []


def test_disable_needs_identity_manage(world):
    client, cognito, _ = world
    reader = {"X-AIGP-Actions": "identity:read", "X-AIGP-Subject": "actor:reader"}
    assert _enabled(client, "bo@example.com", False, headers=reader).status_code == 403
    assert cognito.calls == []
