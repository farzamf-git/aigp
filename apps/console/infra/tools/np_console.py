"""np Console actions as the scripted test users (runbook np-live-batch-1 sections 9 and 10).

- ``aws-config``: prints the AWS config file the np tools read (``AWS_CONFIG_FILE``) from ``np-aws-config.template``,
  with the live-check role ARN from np.toml (``account``, ``live_runner.live_check_role``). It holds no credentials.
- ``hookup-prepare``: the preparer sends the newest probe-kit ``hookup-request.json`` (``POST /v1/execute/hookups``).
- ``hookup-approve [--hookup-ref REF]``: the operator (a second person: self-approval is 403) approves, then polls
  until the execution ends.
- ``hub-publish --hub-file FILE``: the controller (``console-admin``) publishes a hub version (``use_case_kit.hub_publish``).
  Then one canary Try-the-agent call must answer the agent's declared JSON, or a CANARY FLAG line names the request id
  and the exit code is 1 (no rollback). ``--canary``/``--no-canary``; on by default in np.
- ``live-checks``: batch-1 B1-auth, C2-personas and C2-self-approval, one receipt each under ``build/live/batch-1/checks``.
- ``release``: Control's release path (DR39): the builder submits the request's first-stage records as a release, the
  controller approves the evidence and the release; ``--stage S --release-ref R`` approves a promoted stage's copies.
- ``approve-records [--stage S] [--kit-digest D] [--reject] [--reason R]``: the controller approves (or rejects) the
  records Build submitted for the request's kit directly, without a release (np has no certified candidate).

The Console URL and every stack output come from the live-state register; the test users and their secret files
are np.toml ``[np_acceptance.users]``, and each password is read from ``.local-secrets/`` (git-ignored), never the
owner's account. Tokens stay in memory. ``--visible`` shows the browser. Each prepare and approve answer is written
to the register's hook-up attempt. Console answers pass through unchanged; nothing is retried.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import secrets
import sys
import time
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

from aigp_console_api.demo_mode import separation_of_duties_off

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE = Path(__file__).with_name("np-aws-config.template")
# C2-personas: routes a console-operator may never call (admin, build, control and governance).
FORBIDDEN = ("/v1/admin/users", "/v1/admin/settings", "/v1/build/systems", "/v1/control/profiles",
             "/v1/enterprise/governance")


def sibling_tool(name):
    """Load a sibling tool module from this folder by file name."""
    spec = importlib.util.spec_from_file_location(f"aigp_np_console_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


acceptance = sibling_tool("np_acceptance")
runner, live_state = acceptance.runner, acceptance.sibling_tool("live_state")


def aws_config(config: dict, template: Path = TEMPLATE) -> str:
    """Render the AWS config file text with the live-check role, its ARN and the Region from the environment data."""
    name = config["live_runner"]["live_check_role"]
    return template.read_text(encoding="utf-8").format(role_arn=f"arn:aws:iam::{config['account']}:role/{name}",
                                                       role=name, region=config["region"])


def console(config: dict, register, *, visible: bool = False, root: Path = ROOT, send=acceptance.http_send):
    """Return a Console client that signs in the np test users from the register's Console URL."""
    url = register.require(f"stacks.{config['stacks']['console']}.outputs.ConsoleUrl").rstrip("/")
    sign_in = lambda *args: acceptance.browser_token(*args, headless=not visible)  # noqa: E731
    return acceptance.Console(url, acceptance.Tokens(config["np_acceptance"]["users"], url, root=root,
                                                     sign_in=sign_in), send=send)


def record(register, ref: str, view: dict) -> None:
    """The Console's answer on the register's hook-up attempt (probe_kit.py hookup-request recorded it)."""
    attempt = register.require(f"hookup_attempts.{ref}", max_age=None)
    register.set(f"hookup_attempts.{ref}", attempt.model_copy(update={
        "status": str(view.get("status") or attempt.status), "observed_at": register.clock(),
        "execution_arn": view.get("execution_arn") or attempt.execution_arn}))


def newest_ref(register) -> str:
    """The hook-up attempt the register observed last (probe_kit.py hookup-request records each request)."""
    attempts = register.load().hookup_attempts.values()
    if not attempts:
        raise runner.Refused("the live-state register holds no hook-up attempt; run probe_kit.py hookup-request")
    return max(attempts, key=lambda item: item.observed_at).hookup_ref


def hookup_prepare(config: dict, register, desk, request: Path) -> dict:
    """Send the hook-up request as the preparer and record the answer in the register."""
    status, view, _ = desk.call("preparer", "POST", "/v1/execute/hookups", json.loads(request.read_text("utf-8")))
    if status not in (200, 201):
        raise runner.Refused(f"prepare answered {status}: {json.dumps(view)[:4000]}")
    record(register, view["hookup_ref"], view)
    return view


def hookup_approve(config: dict, register, desk, ref: str, *, sleep=time.sleep) -> dict:
    """Approve a hook-up as the operator, then poll until it ends or the deadline passes (status UNKNOWN)."""
    status, view, _ = desk.call("operator", "POST", f"/v1/execute/hookups/{ref}/approve")
    if status != 200:
        raise runner.Refused(f"approve {ref} answered {status}: {json.dumps(view)[:4000]}")
    record(register, ref, view)
    settings = config["np_acceptance"]
    for _ in range(settings["deadlines_seconds"]["hookup"] // settings["poll_seconds"]):
        status, view, _ = desk.call("operator", "GET", f"/v1/execute/hookups/{ref}")
        if status >= 400:
            raise runner.Refused(f"GET {ref} answered {status}: {json.dumps(view)[:4000]}")
        record(register, ref, view)
        if str(view.get("status")).upper() in acceptance.TERMINAL:
            return view
        sleep(settings["poll_seconds"])
    return {**view, "status": "UNKNOWN", "reason": "the hook-up deadline passed"}


def release(config: dict, desk, request: dict, *, stage: str | None = None, release_ref: str | None = None,
            candidate_ref: str | None = None, conformance_report_digest: str | None = None) -> dict:
    """Control's release path as the scripted users (DR39). Without ``stage``: the builder submits the release of the
    request's first-stage records (``build:nominate``), then the controller, a second person, approves the evidence and
    the release (``control:activate``), which approves those records in the stage registry. With ``stage``: the
    controller approves that promoted stage's copied records (the request ``aigp promote`` prepared)."""
    from agentic_harness_delivery.deployment.hookup_kit import REGISTRY_RECORD_IDS, HookupKit

    records = request["inputs"].get(REGISTRY_RECORD_IDS)
    if not records:
        raise runner.Refused(f"the request names no {REGISTRY_RECORD_IDS}; run the hook-up request first")

    def answer(status, view, what):
        if status not in (200, 201):
            raise runner.Refused(f"{what} answered {status}: {json.dumps(view)[:4000]}")
        return view

    def path(ref, step):
        return f"/v1/control/releases/{urllib.parse.quote(ref, safe='')}/{step}"

    scope = live_state.hub_value(config, "scope_ref")
    if stage is not None:
        if not release_ref:
            raise runner.Refused("a stage approval names the approved release: --release-ref")
        status, listed, _ = desk.call("controller", "GET", f"/v1/control/releases?scope_ref={urllib.parse.quote(scope)}")
        current = next((item for item in answer(status, listed, "list releases") if item["release_ref"] == release_ref),
                       None)
        if current is None:
            raise runner.Refused(f"no release {release_ref} in {scope}")
        return answer(*desk.call("controller", "POST", path(release_ref, f"stages/{stage}/approve"),
                                 {"expected_version": current["version"], "registry_record_ids": records})[:2],
                      f"approve the {stage} records")
    if not candidate_ref or not conformance_report_digest:
        raise runner.Refused("a release names its certified Build candidate: --candidate-ref and "
                             "--conformance-report-digest")
    envelope = json.loads(base64.b64decode(request["kit_envelope"]))
    kit = HookupKit.model_validate_json(base64.b64decode(envelope["payload"]))
    view = answer(*desk.call("builder", "POST", "/v1/control/releases", {
        "candidate_ref": candidate_ref, "kit_digest": kit.digest, "conformance_report_digest": conformance_report_digest,
        "control_scope_ref": scope, "stage": request["stage"], "registry_record_ids": records})[:2], "submit")
    for step in ("evidence/approve", "approve"):
        view = answer(*desk.call("controller", "POST", path(view["release_ref"], step),
                                 {"expected_version": view["version"]})[:2], step)
    return view


def approve_records(config: dict, desk, request: dict, *, stage: str | None = None, kit_digest: str | None = None,
                    reject: bool = False, reason: str = "np registry flow") -> dict:
    """The controller decides on the request's Build-submitted records without a release
    (``POST /v1/control/registry/records/approve|reject``); the Console refuses another kit's or a non-pending record."""
    from agentic_harness_delivery.deployment.hookup_kit import REGISTRY_RECORD_IDS, HookupKit

    records = request["inputs"].get(REGISTRY_RECORD_IDS)
    if not records:
        raise runner.Refused(f"the request names no {REGISTRY_RECORD_IDS}; run the hook-up request first")
    envelope = json.loads(base64.b64decode(request["kit_envelope"]))
    digest = HookupKit.model_validate_json(base64.b64decode(envelope["payload"])).digest
    if kit_digest not in (None, digest):
        raise runner.Refused(f"--kit-digest {kit_digest} is not the request's kit {digest}")
    status, view, _ = desk.call("controller", "POST", f"/v1/control/registry/records/{'reject' if reject else 'approve'}",
                                {"control_scope_ref": live_state.hub_value(config, "scope_ref"),
                                 "stage": stage or request["stage"], "kit_digest": digest,
                                 "registry_record_ids": records, "reason": reason})
    if status != 200:
        raise runner.Refused(f"registry records answered {status}: {json.dumps(view)[:4000]}")
    return view


# --- batch-1 live checks ------------------------------------------------------------------------------------

def claims(token: str) -> dict:
    """Return the authorization claims of a JWT without verifying it (evidence only)."""
    body = token.split(".")[1]
    found = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return {key: found.get(key) for key in ("client_id", "token_use", "scope", "cognito:groups", "exp", "iss")}


def gateway_call(url: str, token: str | None, send=acceptance.http_send) -> dict:
    """Send one MCP tools/list call to the Gateway and return its status, body excerpt and request id."""
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    status, body, response = send("POST", url, headers, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return {"status": status, "body": json.dumps(body)[:300], "x-amzn-requestid": response.get("x-amzn-requestid")}


def auth_verdict(no_token: int, other_client: int | None) -> str:
    """B1-auth: no token is 401 and another pool client's token is refused (no other token: BLOCKED)."""
    if no_token != 401:
        return "FAIL"
    if other_client is None:
        return "BLOCKED"
    return "PASS" if other_client in (401, 403) else "FAIL"


def persona_row(desk, who: str, groups: list[str], role_actions: dict) -> tuple[bool, dict]:
    """C2-personas: the session's actions are roles.json's for the user's groups, its roles and sections the API's
    own session_visibility of them, and every forbidden route answers 403."""
    from aigp_console_api.enterprise import session_visibility

    actions = sorted({action for group in groups for action in role_actions.get(group, ())})
    roles, sections = session_visibility(set(actions))
    status, session, _ = desk.call(who, "GET", "/v1/session")
    row = {"groups": groups, "session_status": status, "console_roles": session.get("console_roles"),
           "visible_sections": session.get("visible_sections"), "subject": session.get("subject"),
           "actions_match_roles_json": session.get("actions") == actions, "forbidden": {}}
    ok = status == 200 and row["actions_match_roles_json"] and list(row["console_roles"] or []) == list(roles) \
        and list(row["visible_sections"] or []) == list(sections)
    for path in FORBIDDEN:
        code, view, _ = desk.call(who, "GET", path)
        row["forbidden"][path] = {"status": code, "detail": str(view.get("detail"))[:120]}
        ok &= code == 403
    return ok, row


def other_client_token(domain: str, client_id: str, redirect_uri: str, user: tuple[str, str], *, visible=False):
    """Authorization code + PKCE on another pool client; the redirect is caught in the browser, never served."""
    import httpx
    from playwright.sync_api import sync_playwright

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = domain + "/oauth2/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": "openid email",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": secrets.token_hex(8)})
    caught: dict = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not visible, channel="chrome")
        context = browser.new_context()
        context.on("request", lambda item: item.url.startswith(redirect_uri) and caught.setdefault("url", item.url))
        page = context.new_page()
        page.goto(url)
        acceptance.sign_in_form(page, *user)
        for _ in range(60):
            if "url" in caught:
                break
            page.wait_for_timeout(1000)
        browser.close()
    query = urllib.parse.parse_qs(urllib.parse.urlparse(caught.get("url", "")).query)
    if "code" not in query:
        return None, {"error": query.get("error") or "no redirect to the client callback"}
    response = httpx.post(domain + "/oauth2/token", timeout=30, data={
        "grant_type": "authorization_code", "client_id": client_id, "code": query["code"][0],
        "redirect_uri": redirect_uri, "code_verifier": verifier})
    if response.status_code != 200:
        return None, {"token_exchange_status": response.status_code, "body": response.text[:200]}
    return response.json()["access_token"], {"token_exchange_status": 200}


def self_approval(desk, table, request: dict, ref: str, subject: str | None, now: str) -> tuple[str, str, dict]:
    """C2-self-approval: the preparer re-approves its own expired approval; sent only when the refusal must fire
    before any write (the caller prepared it and the stored approval expired)."""
    status, view, _ = desk.call("preparer", "GET", f"/v1/execute/hookups/{ref}")
    item = table.get_item(Key={"pk": f"{request['use_case_ref']}#{request['stage']}", "sk": str(view.get("kit_digest"))},
                          ConsistentRead=True).get("Item") or {}
    approval = json.loads(item.get("approval") or "{}")
    evidence = {"hookup_ref": ref, "status_call": status, "hookup_status": view.get("status"),
                "prepared_by_is_caller": view.get("prepared_by") == subject,
                "stored_approval": {"approval_seq": approval.get("approval_seq"), "not_after": approval.get("not_after"),
                                    "prepared_by_is_caller": approval.get("prepared_by") == subject}}
    if not (status == 200 and evidence["prepared_by_is_caller"] and evidence["stored_approval"]["prepared_by_is_caller"]
            and approval.get("not_after", now) < now):
        return "BLOCKED", "the caller is not the preparer of an expired approval; nothing sent", evidence
    code, answer, _ = desk.call("preparer", "POST", f"/v1/execute/hookups/{ref}/reapprove")
    evidence["reapprove"] = {"status": code, "detail": answer.get("detail")}
    if waiver := separation_of_duties_off():  # demo (hardening.toml): the preparer may re-approve, recorded as off
        evidence["separation_of_duties"] = waiver
        result = "PASS" if code == 200 else "FAIL"
    else:
        result = "PASS" if code == 403 and "preparer" in str(answer.get("detail")) else "FAIL"
    return result, f"preparer re-approving its own hook-up {ref} -> {code}", evidence


def check_receipt(check: str, result: str, summary: str, evidence: dict) -> dict:
    """One batch check receipt (schema: check_receipt.schema.json; the X-8 milestone reads it)."""
    return {"check": check, "result": result, "summary": summary, "evidence": evidence,
            "at": datetime.now(UTC).isoformat()}


def live_checks(config: dict, register, desk, session, args) -> list[dict]:
    """Run the batch-1 B1-auth, C2-personas and C2-self-approval checks; write one receipt each."""
    out = ROOT / config["live_runner"]["receipts_dir"] / config["np_acceptance"]["wave"] / "checks"
    role_actions = json.loads((ROOT / "apps/console/infra/config/roles.json").read_text("utf-8"))["role_actions"]
    gateway = register.require(f"stacks.{config['stacks']['gateway_foundation']}.outputs.GatewayUrl")
    tokens, receipts = desk.tokens, []

    def write(check, result, summary, evidence):
        receipts.append(runner.write_receipt(out / f"{check}.json", check_receipt(check, result, summary, evidence)))
        print(check, result, "|", summary, flush=True)

    evidence = {"no_token": gateway_call(gateway, None), "allowed_client": gateway_call(gateway, tokens("operator"))}
    other = None
    if args.other_client_id:
        user = config["np_acceptance"]["users"]["operator"]
        password = (ROOT / user["secret"]).read_text("utf-8").strip()
        other, evidence["other_client_sign_in"] = other_client_token(
            config["identity"]["ExternalLoginOrigin"], args.other_client_id, args.other_redirect_uri,
            (user["username"], password), visible=args.visible)
    if other:
        evidence["other_client"] = {**gateway_call(gateway, other), "claims": claims(other)}
    verdict = auth_verdict(evidence["no_token"]["status"], evidence["other_client"]["status"] if other else None)
    write("B1-auth", verdict, f"no token -> {evidence['no_token']['status']}; other client -> "
          f"{evidence['other_client']['status'] if other else 'not obtained'}", evidence)
    rows, ok = {}, True
    for who in ("operator", "preparer"):
        passed, rows[who] = persona_row(desk, who, claims(tokens(who))["cognito:groups"] or [], role_actions)
        ok &= passed
    write("C2-personas", "PASS" if ok else "FAIL", "sessions match roles.json and session_visibility; forbidden "
          "routes 403" if ok else "see evidence", rows)
    request = json.loads(acceptance.LiveState(session, config).hookup_request().read_text("utf-8"))
    ref = args.hookup_ref or newest_ref(register)
    table = session.resource("dynamodb", config=runner.CLIENT_CONFIG).Table(
        register.require(f"stacks.{config['np_acceptance']['hookup_stack']}.outputs.HookupTableName"))
    write("C2-self-approval", *self_approval(desk, table, request, ref, rows["preparer"]["subject"],
                                             datetime.now(UTC).isoformat()))
    return receipts


def main(argv=None, *, session_factory=None) -> int:
    """Parse the command line and run one np Console action; return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["aws-config", "hookup-prepare", "hookup-approve", "hub-publish",
                                            "live-checks", "release", "approve-records"])
    parser.add_argument("--environment", required=True, help="Environment data file apps/console/infra/config/<name>.toml")
    parser.add_argument("--hookup-ref", help="hookup-approve and live-checks: default the newest attempt")
    parser.add_argument("--hub-file", type=Path, help="hub-publish: the hub file to publish")
    parser.add_argument("--canary", action=argparse.BooleanOptionalAction, default=None,
                        help="hub-publish: one Try-the-agent call after the publish (default: on)")
    parser.add_argument("--other-client-id", help="live-checks B1-auth: another client of the shared pool")
    parser.add_argument("--other-redirect-uri", help="live-checks B1-auth: that client's callback URL")
    parser.add_argument("--visible", action="store_true", help="show the browser while a test user signs in")
    parser.add_argument("--request", type=Path, help="release, approve-records: the hook-up request (default: the newest prepared one; "
                        "approve-records --stage S: S's newest)")
    parser.add_argument("--stage", help="release: approve this promoted stage's copied records (needs --release-ref); "
                                        "approve-records: the stage registry (default: the request's stage)")
    parser.add_argument("--kit-digest", help="approve-records: refuse unless the request's kit has this digest")
    parser.add_argument("--reject", action="store_true", help="approve-records: reject instead of approve")
    parser.add_argument("--reason", default="np registry flow", help="approve-records: the audit reason")
    parser.add_argument("--release-ref", help="release --stage: the approved release")
    parser.add_argument("--candidate-ref", help="release: the certified Build candidate")
    parser.add_argument("--conformance-report-digest", help="release: the candidate's conformance report digest")
    args = parser.parse_args(argv)
    config = live_state.environment_config(args.environment)
    if args.command == "aws-config":
        print(aws_config(config), end="")
        return 0
    register = live_state.Register.for_environment(args.environment)
    desk = console(config, register, visible=args.visible)
    flagged = False
    try:
        if args.command == "hookup-prepare":
            view = hookup_prepare(config, register, desk, acceptance.LiveState(None, config).hookup_request())
        elif args.command == "hookup-approve":
            view = hookup_approve(config, register, desk, args.hookup_ref or newest_ref(register))
        elif args.command == "release":
            path = args.request or acceptance.LiveState(None, config).hookup_request()
            view = release(config, desk, json.loads(path.read_text("utf-8")), stage=args.stage,
                           release_ref=args.release_ref, candidate_ref=args.candidate_ref,
                           conformance_report_digest=args.conformance_report_digest)
        elif args.command == "approve-records":  # --stage S: S's own request, so its record IDs are S's
            path = args.request or acceptance.LiveState(None, config).hookup_request(args.stage)
            view = approve_records(config, desk, json.loads(path.read_text("utf-8")), stage=args.stage,
                                   kit_digest=args.kit_digest, reject=args.reject, reason=args.reason)
        else:
            import boto3

            session = (session_factory or boto3.Session)(region_name=config["region"])
            runner.install_guards(session, config)
            if args.command == "hub-publish":
                if args.hub_file is None:
                    parser.error("hub-publish needs --hub-file")
                view = acceptance.hub_publisher(session, config, desk.tokens)(
                    json.loads(args.hub_file.read_text("utf-8")))
                if args.canary is not False:
                    line = acceptance.canary(session, config, desk)
                    print(line, file=sys.stderr)
                    view, flagged = {**view, "canary": line}, not line.startswith("CANARY PASS")
            else:
                view = {"receipts": [item["check"] for item in live_checks(config, register, desk, session, args)]}
    except (runner.Refused, live_state.LiveStateError) as refused:
        print(f"STOP: {refused}", file=sys.stderr)
        return 2
    print(json.dumps(view, sort_keys=True, default=str)[:4000])
    return 1 if flagged else 0


if __name__ == "__main__":
    raise SystemExit(main())
