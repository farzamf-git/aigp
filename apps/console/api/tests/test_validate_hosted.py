"""Tests for validate_hosted.py: hosted test users, scopes and the hosted journey defaults."""

import json
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "apps/console/infra/tools"))
import live_state  # noqa: E402
import validate_hosted  # noqa: E402

from apps.console.api.tests.aws_shapes import shaped  # noqa: E402

ACCOUNT = tomllib.loads((ROOT / "apps/console/infra/config/np.toml").read_text())["account"]


class FakeRegistry:
    """Fake hosted test-user registry that records usernames."""
    prefix = "aigp-np-"

    def __init__(self):
        self.rows = []

    def register(self, username, slot):
        """Record a username."""
        self.rows.append(username)

    def forget(self, username):
        """Remove a username."""
        self.rows.remove(username)


@shaped("cognito-idp", "sts")
class FakeClient:
    """Fake Cognito and STS client for hosted validation."""
    class exceptions:
        """The Cognito client exceptions the tool catches."""
        class UserNotFoundException(Exception):
            """Cognito user-not-found error."""
            pass

    def get_caller_identity(self):
        """Return the np account as the caller."""
        return {"Account": ACCOUNT}

    def admin_delete_user(self, **_):
        """Accept a user delete."""
        return None


class FakeSession:
    """Fake boto3 session that returns the fake client."""
    def __init__(self, **_):
        pass

    def client(self, *_, **__):
        """Return the fake client."""
        return FakeClient()


@pytest.fixture(autouse=True)
def explicit_hookup_request(monkeypatch):
    """An explicit request file overrides the register default, so these tests read no register."""
    monkeypatch.setenv(validate_hosted.HOOKUP_REQUEST_ENV, "/explicit/hookup-request.json")


@pytest.mark.parametrize("setting", [True, None])  # on or missing: a second Operator approves
def test_np_users_include_superuser_and_identity_admin_and_leave_the_registry_clean(tmp_path, monkeypatch,
                                                                                    separation_of_duties, setting):
    separation_of_duties(setting)
    outputs = tmp_path / "outputs.json"
    outputs.write_text(json.dumps({"ConsoleUrl": "https://console.example", "ConsoleUserPoolId": "pool"}))
    created, environments, registry = [], [], FakeRegistry()
    monkeypatch.setattr(validate_hosted.boto3, "Session", FakeSession)
    monkeypatch.setattr(validate_hosted, "create", lambda *args: created.append((args[3], args[4], list(registry.rows))))
    monkeypatch.setattr(validate_hosted.subprocess, "run", lambda *_, env, **__: environments.append(env))
    validate_hosted.validate(ACCOUNT, "us-west-2", outputs, tmp_path / "owner.json", tmp_path / "report.json", registry,
                             environment="np")
    assert {group for _, group, _ in created} >= {"superuser", "identity-admin", "admin"}
    assert all(name.startswith("aigp-np-acceptance-") and name in rows for name, _, rows in created)  # registered first
    assert "AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE" in environments[0]
    assert "AIGP_CONSOLE_IDENTITY_ADMIN_CREDENTIALS_FILE" in environments[0]
    # The journey's approver is a second Operator: the preparer may not approve its own review.
    assert len({name for name, group, _ in created if group == "operator"}) >= 2
    assert environments[0]["AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE"] != environments[0]["AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE"]
    assert registry.rows == []


def test_shared_pool_scopes_come_from_the_artifact_and_a_missing_cross_scope_group_skips(tmp_path, monkeypatch, capsys):
    outputs = tmp_path / "outputs.json"
    outputs.write_text(json.dumps({"ConsoleUrl": "https://console.example", "ConsoleUserPoolId": "pool",
                                   "ConsoleProvisioningMode": "verified_groups"}))
    reference = ["application:reference", "environment:reference"]
    grants = {"console-admin": [*reference, "hub:np"], **{f"console-{group}": reference for group in
              ("builder", "identity-admin", "operator", "superuser")}}
    created, environments = [], []
    monkeypatch.setattr(validate_hosted.boto3, "Session", FakeSession)
    monkeypatch.setattr(validate_hosted, "group_scopes", lambda session, outputs: grants)
    monkeypatch.setattr(validate_hosted, "create", lambda *args: created.append((args[4], args[5])))
    monkeypatch.setattr(validate_hosted.subprocess, "run", lambda *_, env, **__: environments.append(env))
    monkeypatch.delenv("AIGP_CONSOLE_CROSSSCOPE_CREDENTIALS_FILE", raising=False)
    validate_hosted.validate(ACCOUNT, "us-west-2", outputs, tmp_path / "owner.json", tmp_path / "report.json",
                             environment="np")
    assert dict(created) == {group.removeprefix("console-"): scopes for group, scopes in grants.items()}
    assert "AIGP_CONSOLE_CROSSSCOPE_CREDENTIALS_FILE" not in environments[0]
    assert "Skipping the cross-scope user" in capsys.readouterr().out


def test_separation_of_duties_off_creates_no_approver_and_the_operator_approves(tmp_path, monkeypatch,
                                                                               separation_of_duties):
    separation_of_duties(False)  # demo (owner 2026-12-12): journey.spec.ts lets the Operator approve its own plan
    outputs = tmp_path / "outputs.json"
    outputs.write_text(json.dumps({"ConsoleUrl": "https://console.example", "ConsoleUserPoolId": "pool"}))
    created, environments = [], []
    monkeypatch.setattr(validate_hosted.boto3, "Session", FakeSession)
    monkeypatch.setattr(validate_hosted, "create", lambda *args: created.append((args[3], args[4])))
    monkeypatch.setattr(validate_hosted.subprocess, "run", lambda *_, env, **__: environments.append(env))
    monkeypatch.setenv("AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE", "/stale/approver.json")
    validate_hosted.validate(ACCOUNT, "us-west-2", outputs, tmp_path / "owner.json", tmp_path / "report.json",
                             environment="np")
    assert [group for _, group in created].count("operator") == 2  # the operator and the cross-scope user
    assert not any("-approver-" in name for name, _ in created)
    assert "AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE" not in environments[0]


PIN, OLD = "a" * 40, "b" * 40


def test_journey_defaults_to_the_latest_succeeded_dev_request_and_refuses_an_old_kit(tmp_path, monkeypatch):
    """The owner ran an old kit's request (probe-dev-45): approval answered 409. The register picks the request."""
    config = live_state.environment_config("np")
    use_case = config["kit"]["use_case"]
    ref, stage = f"use-case:{use_case}", live_state.cd_stages(config)[0]
    register = live_state.Register(tmp_path / "live-state.json", "np")
    register.record("use_cases", use_case, live_state.UseCaseSnapshotRecord, use_case_ref=ref,
                    application_ref=f"application:{use_case}", version=3, kit_repository="kit", kit_commit=PIN)

    def attempt(seq, status, revision):
        folder = tmp_path / f"probe-{stage}-{seq}"
        folder.mkdir()
        (folder / "hookup-request.json").write_text("{}")
        (folder / "kit-source-revision").write_text(revision + "\n")
        register.record("hookup_attempts", f"hookup:{ref}:{stage}:{seq}", live_state.HookupAttemptRecord,
                        hookup_ref=f"hookup:{ref}:{stage}:{seq}", use_case_ref=ref, stage=stage, attempt_seq=seq,
                        status=status, request=str(folder / "hookup-request.json"))
        return folder / "hookup-request.json"

    attempt(1, "SUCCEEDED", OLD)
    current = attempt(2, "SUCCEEDED", PIN)
    attempt(3, "FAILED", PIN)
    assert validate_hosted.hookup_request(register, config) == current

    outputs = tmp_path / "outputs.json"
    outputs.write_text(json.dumps({"ConsoleUrl": "https://console.example", "ConsoleUserPoolId": "pool"}))
    environments = []
    monkeypatch.setattr(validate_hosted.boto3, "Session", FakeSession)
    monkeypatch.setattr(validate_hosted, "create", lambda *args: None)
    monkeypatch.setattr(validate_hosted.subprocess, "run", lambda *_, env, **__: environments.append(env))
    monkeypatch.setattr(validate_hosted.live_state.Register, "for_environment", classmethod(lambda cls, _e: register))
    run = lambda **kwargs: validate_hosted.validate(ACCOUNT, "us-west-2", outputs, tmp_path / "owner.json",  # noqa: E731
                                                    tmp_path / "report.json", environment="np", **kwargs)
    monkeypatch.delenv(validate_hosted.HOOKUP_REQUEST_ENV)
    run()
    assert environments[-1][validate_hosted.HOOKUP_REQUEST_ENV] == str(current)
    run(specs=["hosted-e2e/other.spec.ts"])  # a spec that is not the journey needs no request
    assert validate_hosted.HOOKUP_REQUEST_ENV not in environments[-1]
    monkeypatch.setenv(validate_hosted.HOOKUP_REQUEST_ENV, "/owner/choice.json")  # explicit still wins
    run()
    assert environments[-1][validate_hosted.HOOKUP_REQUEST_ENV] == "/owner/choice.json"

    attempt(4, "SUCCEEDED", OLD)  # the newest succeeded attempt is an old kit: fail closed, never fall back
    with pytest.raises(ValueError, match=f"holds kit {OLD}, not the approved record's pin {PIN}"):
        validate_hosted.hookup_request(register, config)
    (tmp_path / f"probe-{stage}-4" / "kit-source-revision").unlink()
    with pytest.raises(ValueError, match="holds kit unknown"):
        validate_hosted.hookup_request(register, config)
