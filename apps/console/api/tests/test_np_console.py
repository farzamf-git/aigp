"""np_console.py: the scripted test users' Console actions, on fakes (no browser, no network, no AWS)."""
import base64
import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("np_console", ROOT / "apps/console/infra/tools/np_console.py")
tool = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = tool
spec.loader.exec_module(tool)
CONFIG = tool.live_state.environment_config("np")
REF = "hookup:use-case:probe:dev:3"
URL = "https://console.example"
T0 = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)


def register(tmp_path):
    """A live-state register holding the np Console stack record."""
    live = tool.live_state.Register(tmp_path / "np.json", "np", clock=lambda: T0)
    live.record("stacks", CONFIG["stacks"]["console"], tool.live_state.StackRecord, name=CONFIG["stacks"]["console"],
                stack_id="stack/console", status="UPDATE_COMPLETE", template_sha256="0" * 64,
                outputs={"ConsoleUrl": URL + "/"}, parameters_digest="sha256:" + "0" * 64)
    live.record("hookup_attempts", REF, tool.live_state.HookupAttemptRecord, hookup_ref=REF,
                use_case_ref="use-case:probe", stage="dev", attempt_seq=3, status="requested")
    return live


class Desk:
    """A Console whose answers are queued per (method, path); every call is kept."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []
        self.tokens = lambda who: f"token-{who}"

    def call(self, who, method, path, body=None):
        """Record the call and return its next queued answer."""
        self.calls.append((who, method, path, body))
        queue = self.answers[(method, path)]
        return (*(queue.pop(0) if len(queue) > 1 else queue[0]), {})


def test_aws_config_names_the_live_check_role_from_np_toml_and_holds_no_credentials():
    text = tool.aws_config(CONFIG)
    role = f"arn:aws:iam::{CONFIG['account']}:role/{CONFIG['live_runner']['live_check_role']}"
    assert f"role_arn = {role}" in text and f"region = {CONFIG['region']}" in text
    live_lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    assert not [line for line in live_lines if line.startswith(("credential_process", "aws_secret", "aws_access"))]
    assert "{" not in text


def test_the_console_url_comes_from_the_register_and_passwords_only_from_local_secrets(tmp_path, monkeypatch):
    (tmp_path / ".local-secrets").mkdir()
    (tmp_path / ".local-secrets/np-preparer-password").write_text("pw\n")
    signed = []
    monkeypatch.setattr(tool.acceptance, "browser_token",
                        lambda url, user, password, headless: signed.append((url, user, password, headless)) or "t")
    desk = tool.console(CONFIG, register(tmp_path), visible=True, root=tmp_path,
                        send=lambda method, url, headers, body: (200, {"url": url}, {}))
    assert desk.call("preparer", "GET", "/v1/session")[1] == {"url": URL + "/v1/session"}
    user = CONFIG["np_acceptance"]["users"]["preparer"]
    assert signed == [(URL, user["username"], "pw", False)] and user["secret"].startswith(".local-secrets/")
    with pytest.raises(tool.runner.Refused, match="np-operator-password is missing"):
        desk.call("operator", "GET", "/v1/session")


def test_prepare_sends_the_request_as_the_preparer_and_records_the_answer(tmp_path):
    live, request = register(tmp_path), tmp_path / "hookup-request.json"
    request.write_text(json.dumps({"stage": "dev"}))
    desk = Desk({("POST", "/v1/execute/hookups"): [(201, {"hookup_ref": REF, "status": "PREPARED"})]})
    tool.hookup_prepare(CONFIG, live, desk, request)
    assert desk.calls == [("preparer", "POST", "/v1/execute/hookups", {"stage": "dev"})]
    assert live.get(f"hookup_attempts.{REF}").status == "PREPARED"
    refused = Desk({("POST", "/v1/execute/hookups"): [(409, {"detail": "attempt_seq taken"})]})
    with pytest.raises(tool.runner.Refused, match="409.*attempt_seq taken"):  # passes through unchanged
        tool.hookup_prepare(CONFIG, live, refused, request)


def test_approve_is_the_operators_and_polls_until_the_execution_ends(tmp_path):
    live, slept = register(tmp_path), []
    desk = Desk({("POST", f"/v1/execute/hookups/{REF}/approve"): [(200, {"status": "APPROVED"})],
                 ("GET", f"/v1/execute/hookups/{REF}"): [(200, {"status": "RUNNING", "execution_arn": "arn:x"}),
                                                         (200, {"status": "SUCCEEDED"})]})
    assert tool.newest_ref(live) == REF
    view = tool.hookup_approve(CONFIG, live, desk, REF, sleep=slept.append)
    assert view["status"] == "SUCCEEDED" and {who for who, *_ in desk.calls} == {"operator"}
    assert slept == [CONFIG["np_acceptance"]["poll_seconds"]]
    attempt = live.get(f"hookup_attempts.{REF}")
    assert (attempt.status, attempt.execution_arn) == ("SUCCEEDED", "arn:x")


@pytest.mark.parametrize(("no_token", "other", "verdict"), [
    (401, 401, "PASS"), (401, 403, "PASS"), (401, 200, "FAIL"), (200, 401, "FAIL"), (401, None, "BLOCKED")])
def test_b1_auth_verdict(no_token, other, verdict):
    assert tool.auth_verdict(no_token, other) == verdict


def test_c2_personas_derive_the_expected_session_from_roles_json_and_session_visibility():
    from aigp_console_api.enterprise import session_visibility

    role_actions = json.loads((ROOT / "apps/console/infra/config/roles.json").read_text())["role_actions"]
    actions = sorted(role_actions["console-operator"])
    roles, sections = session_visibility(set(actions))
    session = {"actions": actions, "console_roles": list(roles), "visible_sections": list(sections), "subject": "s"}
    answers = {("GET", path): [(403, {"detail": "forbidden"})] for path in tool.FORBIDDEN}
    ok, row = tool.persona_row(Desk({**answers, ("GET", "/v1/session"): [(200, session)]}), "operator",
                               ["console-operator"], role_actions)
    assert ok and row["subject"] == "s"
    answers[("GET", tool.FORBIDDEN[0])] = [(200, {})]
    assert not tool.persona_row(Desk({**answers, ("GET", "/v1/session"): [(200, session)]}), "operator",
                                ["console-operator"], role_actions)[0]


def test_claims_read_the_token_body_without_verifying_it():
    body = base64.urlsafe_b64encode(json.dumps({"client_id": "c", "cognito:groups": ["g"]}).encode()).rstrip(b"=")
    assert tool.claims(f"h.{body.decode()}.s")["cognito:groups"] == ["g"]


class Table:
    """Fake DynamoDB approval table holding one approval."""
    def __init__(self, approval):
        self.approval = approval

    def get_item(self, Key, ConsistentRead):  # noqa: N803 - the boto3 parameter names
        """Return the stored approval item."""
        return {"Item": {"approval": json.dumps(self.approval)}}


@pytest.mark.parametrize(("not_after", "result"), [("2026-11-10T00:00:00+00:00", "PASS"),
                                                   ("2026-11-12T00:00:00+00:00", "BLOCKED")])
def test_c2_self_approval_is_sent_only_for_the_callers_own_expired_approval(not_after, result):
    request = {"use_case_ref": "use-case:probe", "stage": "dev"}
    desk = Desk({("GET", f"/v1/execute/hookups/{REF}"): [(200, {"prepared_by": "me", "kit_digest": "sha256:k"})],
                 ("POST", f"/v1/execute/hookups/{REF}/reapprove"): [(403, {"detail": "the preparer cannot approve"})]})
    found, _summary, evidence = tool.self_approval(desk, Table({"prepared_by": "me", "not_after": not_after}),
                                                   request, REF, "me", T0.isoformat())
    assert found == result
    assert (("preparer", "POST", f"/v1/execute/hookups/{REF}/reapprove", None) in desk.calls) == (result == "PASS")
    assert evidence["stored_approval"]["prepared_by_is_caller"]


@pytest.mark.parametrize(("argv", "line", "code"), [
    ([], "CANARY PASS try-agent 200", 0), ([], "CANARY FLAG try-agent 200", 1), (["--no-canary"], None, 0)])
def test_hub_publish_runs_the_canary_by_default_in_np_and_flags_without_rolling_back(tmp_path, monkeypatch, capsys,
                                                                                     argv, line, code):
    """DR32: after the publish, one Try-the-agent call; a FLAG keeps the published head and exits 1."""
    hub = tmp_path / "np-hub-v11.json"
    hub.write_text("{}")
    published, canaried = [], []
    monkeypatch.setattr(tool.live_state.Register, "for_environment", lambda _env: register(tmp_path))
    monkeypatch.setattr(tool, "console", lambda *_, **__: Desk({}))
    monkeypatch.setattr(tool.runner, "install_guards", lambda *_: None)
    monkeypatch.setattr(tool.acceptance, "hub_publisher", lambda *_: lambda doc: published.append(doc) or {"head": 11})
    monkeypatch.setattr(tool.acceptance, "canary", lambda *_: canaried.append(1) or line)
    assert tool.main(["hub-publish", "--environment", "np", "--hub-file", str(hub), *argv], session_factory=lambda **_: object()) == code
    out = capsys.readouterr()
    assert published == [{}] and len(canaried) == (line is not None)
    assert json.loads(out.out)["head"] == 11 and (line is None or line in out.err)


def test_release_is_submitted_by_the_builder_approved_by_the_controller_and_stage_approves_the_copies():
    import urllib.parse

    records = {"probe.RuntimeTarget": {"record_id": "rec-dev", "name": "probe.RuntimeTarget", "record_version": "1"}}
    from agentic_harness_delivery.deployment.hookup_kit import HookupKit

    digest = "sha256:" + "b" * 64
    kit = HookupKit(kit_id="probe", use_case_ref="use-case:probe", agent_ref="agent:probe", package_ref="pkg:probe@1",
                    package_digest=digest, signing_key_ref="key:build", control_bundle_ref="hub:np@1",
                    approved_bundle_version=1, control_bundle_digest=digest, release_seq=1, stages=("dev", "test"))
    envelope = base64.b64encode(json.dumps({"payload": base64.b64encode(
        kit.model_dump_json().encode()).decode()}).encode()).decode()
    request = {"stage": "dev", "kit_envelope": envelope, "inputs": {"registry_record_ids": records}}
    ref, scope = "release:1", tool.live_state.hub_value(CONFIG, "scope_ref")
    base = f"/v1/control/releases/{urllib.parse.quote(ref, safe='')}"
    desk = Desk({("POST", "/v1/control/releases"): [(201, {"release_ref": ref, "version": 1})],
                     ("POST", f"{base}/evidence/approve"): [(200, {"release_ref": ref, "version": 2})],
                     ("POST", f"{base}/approve"): [(200, {"release_ref": ref, "version": 3, "status": "APPROVED"})],
                     ("GET", f"/v1/control/releases?scope_ref={urllib.parse.quote(scope)}"): [
                         (200, [{"release_ref": ref, "version": 3}])],
                     ("POST", f"{base}/stages/test/approve"): [(200, {"release_ref": ref, "version": 4})]})
    view = tool.release(CONFIG, desk, request, candidate_ref="cand:1", conformance_report_digest="sha256:c")
    assert view["status"] == "APPROVED"
    assert [(who, path) for who, _m, path, _b in desk.calls] == [
        ("builder", "/v1/control/releases"), ("controller", f"{base}/evidence/approve"),
        ("controller", f"{base}/approve")]  # two people: the submitter never approves
    submitted = desk.calls[0][3]
    assert submitted["registry_record_ids"] == records and submitted["stage"] == "dev"
    assert submitted["kit_digest"] == kit.digest
    assert [body["expected_version"] for *_r, body in desk.calls[1:]] == [1, 2]

    tool.release(CONFIG, desk, {**request, "stage": "test"}, stage="test", release_ref=ref)
    assert desk.calls[-1] == ("controller", "POST", f"{base}/stages/test/approve",
                              {"expected_version": 3, "registry_record_ids": records})
    with pytest.raises(tool.runner.Refused, match="--release-ref"):
        tool.release(CONFIG, desk, request, stage="test")

    desk = Desk({("POST", "/v1/control/registry/records/approve"): [(200, {"status": "APPROVED"})],
                 ("POST", "/v1/control/registry/records/reject"): [(409, {"detail": "rec-dev is APPROVED"})]})
    assert tool.approve_records(CONFIG, desk, request, kit_digest=kit.digest)["status"] == "APPROVED"
    assert desk.calls[-1][:2] == ("controller", "POST")  # the controller, never the Build submitter
    assert desk.calls[-1][3] == {"control_scope_ref": scope, "stage": "dev", "kit_digest": kit.digest,
                                 "registry_record_ids": records, "reason": "np registry flow"}
    with pytest.raises(tool.runner.Refused, match="409"):  # the Console's refusal stops the run
        tool.approve_records(CONFIG, desk, request, reject=True)
    with pytest.raises(tool.runner.Refused, match="not the request's kit"):
        tool.approve_records(CONFIG, desk, request, kit_digest=digest)


def test_approve_records_with_a_stage_defaults_to_that_stages_newest_request(tmp_path, monkeypatch):
    """approve-records --stage test reads test's request, so the record IDs are the test registry's, not dev's."""
    kit = type("Kit", (), {"digest": "sha256:k"})
    monkeypatch.setattr("agentic_harness_delivery.deployment.hookup_kit.HookupKit.model_validate_json",
                        lambda _raw: kit)
    envelope = base64.b64encode(json.dumps({"payload": base64.b64encode(b"{}").decode()}).encode()).decode()
    requests = {}
    for stage in ("dev", "test"):
        requests[stage] = tmp_path / f"{stage}.json"
        requests[stage].write_text(json.dumps({"stage": stage, "kit_envelope": envelope,
                                               "inputs": {"registry_record_ids": {"agent": f"rec-{stage}"}}}))
    monkeypatch.setattr(tool.acceptance.LiveState, "latest_attempt", lambda _self, stage: (None, requests[stage]))
    monkeypatch.setattr(tool.live_state.Register, "for_environment", lambda _env: register(tmp_path))
    desk = Desk({("POST", "/v1/control/registry/records/approve"): [(200, {"status": "APPROVED"})]})
    monkeypatch.setattr(tool, "console", lambda *_, **__: desk)
    for argv, stage in (([], "dev"), (["--stage", "test"], "test")):
        assert tool.main(["approve-records", "--environment", "np", *argv]) == 0
        assert desk.calls[-1][3]["registry_record_ids"] == {"agent": f"rec-{stage}"}
        assert desk.calls[-1][3]["stage"] == stage


@pytest.mark.parametrize(("setting", "answer", "result"), [(False, 200, "PASS"), (False, 403, "FAIL"),
                                                          (True, 200, "FAIL"), (None, 200, "FAIL")])
def test_c2_self_approval_expects_the_switch(separation_of_duties, setting, answer, result):
    separation_of_duties(setting)  # off (demo): the preparer's re-approval is allowed and recorded
    desk = Desk({("GET", f"/v1/execute/hookups/{REF}"): [(200, {"prepared_by": "me", "kit_digest": "sha256:k"})],
                 ("POST", f"/v1/execute/hookups/{REF}/reapprove"): [(answer, {"detail": "the preparer cannot approve"})]})
    found, _summary, evidence = tool.self_approval(desk, Table({"prepared_by": "me", "not_after": "2026-11-10T00:00:00+00:00"}),
                                                   {"use_case_ref": "use-case:probe", "stage": "dev"}, REF, "me",
                                                   T0.isoformat())
    assert found == result and (evidence.get("separation_of_duties") == "off (demo)") == (setting is False)
