"""np acceptance through the probe agent (plan X-8, runbook np-live-batch-1 sections 4 B, D, E and F).

One runner per demo check that needs the probe agent, so each runs as soon as the probe stack
(the first hub CD stage's stack, ``LiveState.probe_stack``) is ``CREATE_COMPLETE``:

- ``try-agent``: ``POST /v1/build/try-agent`` with a console-builder token; 200 and an answer.
- ``fallback``: reads the hub catalog's primary route, its Gateway fallback chain and its fallback drill, then one
  try-agent call with ``fault: primary_server_error`` (the agent requests the drill alias, demo hardening profile
  only) must answer 200, and the Gateway's spans for that request (Transaction Search, ``aws/spans``; its
  application logs hold no record of a successful HTTP target call) must show the drill rule resolving the primary
  target and the secondary target serving. The primary fails inside the Gateway (``UNROUTABLE``: it does not serve
  the pinned model), so it has no provider span of its own. The client gets no indicator (the Gateway adds none), so
  only the spans prove it; spans that name neither are ``UNKNOWN``. A call without the fault (the restore) must
  answer 200. The fault is per request: nothing stays changed.
- ``budget``: an expiring Executor budget cap (``cap_budget`` on ``/v1/execute/pause``: the overrides channel, so the
  hub head never moves) sets the probe client's use-case limit below any call price, expects 403
  ``BUDGET_EXCEEDED``, then always lifts the cap (``/v1/execute/restore``, a CAS on the cap record).
- ``target-disabled``: Executor pause of the probe client, expects the Gateway's Cedar deny (DR18: the pause is a
  forbid on the policy engine; ``POLICY_DENIED``, a 403 or inside the agent's refusal), then always restores.
  Budget and target-disabled read the restore back: a call no longer refused within the interceptors' AppConfig
  staleness bound (``restore_verified``), else ``UNKNOWN``. A refusal counts as a 403 or inside the 200 answer.
- ``route-disable`` and ``credential-revoke``: the same deny, wait and restore as target-disabled, with the
  Executor's ``disable_route`` on the probe client's one approved route and ``revoke_credential`` on the whole client.
- ``guardrail``: a prompt-attack input; expects ``GUARDRAIL_BLOCKED`` (or ``GUARDRAIL_INTERVENED``).
  ``NOT_APPLICABLE`` where the verified Control bundle edition sets ``GuardrailsDefault`` off (demo; a prod item).
- ``direct-bedrock``: ``SimulatePrincipalPolicy`` on the probe Runtime role, then one real call as that role
  if the live-check role may assume it; expects ``AccessDenied``.
- ``policy-session``: the Gateway's own spans (Transaction Search, ``aws/spans``) for the try-agent request's trace:
  every Runtime -> Gateway tool call (hop 2) shows a temporal policy evaluation
  (``aws.agentcore.policy.temporal.evaluation_invoked``). Hop 2 carries the session only inside the opaque Workload
  Access Token, so the LOG_ONLY tool rate limit (``use_case_kit.py tool-rate-limit``) makes the engine evaluate it there
  (B3, B4). No spans is ``UNKNOWN`` (enable Gateway tracing); so are hop-2 calls under ``LOG_ONLY_ASYNC`` in an
  ENFORCE edition, a mismatch (AWS emits no temporal attributes there; evidence-sources.yaml, DR34).
  ``NOT_APPLICABLE`` before any call where the verified edition's ``HardeningMode`` is not production (DR38: the tool
  rate limit is deferred for demo) or its ``PolicyEngineMode`` is not ENFORCE; production needs a PASS.
- ``memory``: ``GetMemory`` record expiry against the hub's memory rules (D3).
- ``kms``: CloudTrail encryption contexts on the np Gateway key and the probe key against the KMS access
  matrices (B6).
- ``promotion``: the same kit digest through every later stage; the preparer prepares, the operator approves.
- ``rollback``: the first CD stage rolled back to its previous approved kit digest, then always forward again (EXE-9).
- ``flow-cancel-drain``: cancel of a finished hook-up attempt (a receipt, nothing stopped), then a DRAIN override that
  refuses a new start, then always its restore (T9.15; AIGP's own flow only, nothing starts). ``NOT_APPLICABLE``,
  with no cancel or drain sent, where the verified edition's ``HardeningMode`` is not production (gaps 61, 62).
- ``all --change <type>``: the checks that change type affects (``CHANGE_CHECKS``); the others report
  ``NOT_APPLICABLE``. Only ``--change promotion`` runs every check. The checks that change state run one at a time in
  ``CHECKS`` order, then the ``read_only`` ones side by side (``run_round``); lines print in ``CHECKS`` order.
- ``milestone``: the X-8 milestone receipt from every receipt (steps with call and execution IDs, each Demo
  and Both gap of plan section 20 with its receipt or demo-scope entry, the green runs np.toml's
  ``[np_acceptance] milestone_runs`` requires, Gateway retries and 503).

Live values come from deployed stack outputs and the ``build/live/<wave>/`` receipts (``LiveState``) until
the live-state register lands. Runs only as ``aigp-np-live-check`` after the live-runner preflight. Tokens are
held in memory only; receipts go through ``live_runner.write_receipt`` (redacted, digested). AWS and Gateway
errors pass through unchanged; a missed data deadline is ``UNKNOWN``, never a pass.
"""

from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote

from agentic_harness.core.control_bundle import BudgetRule

ROOT = Path(__file__).resolve().parents[4]
PLAN = ROOT / "docs/ROADMAP.md"
MATRICES = ROOT / "apps/console/infra/kms-access-matrix"
EVIDENCE_SOURCES = Path(__file__).with_name("evidence-sources.yaml")  # DR34: who emits each check's evidence
SPANS_LOG_GROUP = "aws/spans"  # CloudWatch Transaction Search: X-Ray spans as structured logs
# Span attributes of temporal policy evaluation (policy-temporal.html, Observability); the "invoked" field's owner is
# evidence-sources.yaml (policy-session), read through temporal_invoked().
TEMPORAL_LATENCY = "aws.agentcore.policy.temporal.latency_ms"
EXTRA_CODES = ("BUDGET_EXCEEDED", "GUARDRAIL_INTERVENED")
# DR18: a Cedar deny comes from the Gateway itself, not an AIGP refusal code; its text names the authorization.
POLICY_DENIED = "POLICY_DENIED"
# AgentCore's own wording (np 15 Nov): "Policy evaluation denied due to <policy>", "... not allowed due to policy
# enforcement" (HTTP 403, or JSON-RPC -32002 inside a 200).
POLICY_DENIAL = re.compile(r"(?i)authoriz\w* denied|denied by (?:the )?polic|not authorized|policy (?:engine |evaluation )?den"
                           r"|due to policy enforcement")
TERMINAL = ("SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED")
# The Console access token lasts 20 minutes: sign in again when fewer than this many seconds are left.
TOKEN_REFRESH_SECONDS = 120
ID_KEYS = re.compile(r"(?i)(request_?id|execution_?arn|session_id|hookup_ref|call_id|event_?id|cognito_request_id)$")


def aws_source(check: str) -> dict:
    """The check's AWS-emitted evidence source (evidence-sources.yaml): its mode and the reason it is UNKNOWN."""
    import yaml

    sources = yaml.safe_load(EVIDENCE_SOURCES.read_text(encoding="utf-8"))[check]
    return next(item for item in sources if item["source"] == "aws_service")


def temporal_invoked() -> str:
    """The span attribute that says temporal evaluation ran (owner: evidence-sources.yaml policy-session field)."""
    return aws_source("policy-session")["field"].removeprefix("attributes.")


def sibling_tool(name):
    """Load a fixed sibling tool (repository code) by file name, as host.py does."""
    spec = importlib.util.spec_from_file_location(f"aigp_console_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


runner = sibling_tool("live_runner")
use_case_kit = sibling_tool("use_case_kit")


# --- Live state ------------------------------------------------------------------------------------------

class ReleaseUnknown(Exception):
    """The live Console release cannot be shown to be the approved one: the check is UNKNOWN and is not run."""


class LiveState:
    """Live values read from deployed stacks and the wave's receipts (the live-state register replaces these)."""

    def __init__(self, session, config: dict, root: Path = ROOT):
        self.session, self.config, self.root = session, config, root
        self.settings = config["np_acceptance"]
        self.wave_dir = root / config["live_runner"]["receipts_dir"] / self.settings["wave"]
        self._stacks: dict[str, dict] = {}

    def stack(self, name: str) -> dict:
        """Return a stack's status, outputs and resources (cached per run)."""
        if name not in self._stacks:
            cfn = self.session.client("cloudformation", config=runner.CLIENT_CONFIG)
            found = cfn.describe_stacks(StackName=name)["Stacks"][0]
            resources = [item for page in cfn.get_paginator("list_stack_resources").paginate(StackName=name)
                         for item in page["StackResourceSummaries"]]
            self._stacks[name] = {
                "status": found["StackStatus"],
                "outputs": {item["OutputKey"]: item["OutputValue"] for item in found.get("Outputs") or ()},
                "resources": {item["LogicalResourceId"]: item.get("PhysicalResourceId", "") for item in resources}}
        return self._stacks[name]

    def output(self, name: str, key: str) -> str:
        """Return one stack output; refuse when the stack has none by that name."""
        outputs = self.stack(name)["outputs"]
        if key not in outputs:
            raise runner.Refused(f"stack {name} has no output {key}")
        return outputs[key]

    def probe(self) -> dict:
        """Return the probe stack; refuse unless it is CREATE_COMPLETE or UPDATE_COMPLETE."""
        found = self.stack(self.probe_stack())
        if found["status"] not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
            raise runner.Refused(f"{self.probe_stack()} is {found['status']}; the checks wait for COMPLETE")
        return found

    def probe_stack(self) -> str:
        """The first hub CD stage's stack of the approved client's use case, as the hook-up flow names it."""
        live_state = sibling_tool("live_state")
        return live_state.stage_stacks(self.config, self.client()["allocation"]["use_case"])[
            live_state.cd_stages(self.config)[0]]

    def client(self) -> dict:
        """The np Console client as approved (registration refs, budget, tools)."""
        data = self.root / self.config["approved_configuration"]["data"]
        return json.loads(data.read_text(encoding="utf-8"))["client"]

    def hub(self) -> dict:
        """Return the hub file as a dict."""
        return json.loads((self.root / self.settings["hub_file"]).read_text(encoding="utf-8"))

    def receipt(self, name: str) -> Any:
        """Return one receipt from the wave folder."""
        return json.loads((self.wave_dir / name).read_text(encoding="utf-8"))

    def latest_attempt(self, stage: str, status: str | None = None) -> tuple[Any, Path]:
        """The register's latest attempt of the approved client's use case at ``stage`` and the request file it names
        (T4.3: the register owns both, never a folder scan or a capped Console probe); Refused names the key."""
        live_state = sibling_tool("live_state")  # a fresh module per load: its Missing, not another load's
        register = live_state.Register.for_environment(self.config["environment"], self.root)
        try:
            attempt = register.latest_attempt(self.client()["allocation"]["use_case"], stage, status=status)
        except live_state.Missing as missing:
            raise runner.Refused(str(missing)) from None
        path = Path(attempt.request) if attempt.request else None
        if path is None or not path.is_file():
            raise runner.Refused(f"hookup_attempts.{attempt.hookup_ref}.request names no file ({attempt.request}); "
                                 "run use_case_kit.py hookup-request to record a request with its attempt")
        return attempt, path

    def hookup_request(self, stage: str | None = None) -> Path:
        """The request of the register's latest attempt at ``stage`` (default: the first hub CD stage;
        use_case_kit.py hookup-request records it)."""
        return self.latest_attempt(stage or sibling_tool("live_state").cd_stages(self.config)[0])[1]

    def temporal_policies(self) -> list[str] | None:
        """The engine's tool-rate-limit (temporal) policies from the live-state register; None when it holds no engine."""
        state = sibling_tool("live_state").Register.for_environment(self.config["environment"], self.root).load()
        if not state.policy_engines:
            return None
        return sorted(name for engine in state.policy_engines.values() for name in engine.policies
                      if name.startswith("tool_rate_limit_"))

    def pre_release(self) -> str:
        """The deployed Console stack's Changes digest (the live-state register, its one owner); ``ReleaseUnknown``
        when the register cannot answer or the wave's approved-digests.json names another digest."""
        live_state, name = sibling_tool("live_state"), self.config["stacks"]["console"]
        try:
            live = live_state.Register.for_environment(self.config["environment"], self.root).require(
                f"stacks.{name}.change_set_digest")
        except live_state.LiveStateError as error:
            raise ReleaseUnknown(str(error)) from error
        approved = self.receipt("approved-digests.json").get(live_state.approval_key(name))
        if live != approved:
            raise ReleaseUnknown(f"{name} is live at {live}, but approved-digests.json approves {approved}")
        return live

    def gateway_head(self) -> dict | None:
        """The Gateway head document (the outbox's) of its newest deployment, or None when that is not COMPLETE."""
        foundation = self.config["stacks"]["gateway_foundation"]
        application, environment, profile = (self.output(foundation, key) for key in (
            "GatewayControlApplicationId", "GatewayHeadEnvironmentId", "GatewayHeadProfileId"))
        appconfig = self.session.client("appconfig", config=runner.CLIENT_CONFIG)
        deployment = sibling_tool("wiring_preflight").latest_deployment(appconfig, application, environment, profile)
        if not deployment or deployment.get("State") != "COMPLETE":
            return None
        body = appconfig.get_hosted_configuration_version(ApplicationId=application, ConfigurationProfileId=profile,
                                                          VersionNumber=int(deployment["ConfigurationVersion"]))["Content"]
        return json.loads(body.read() if hasattr(body, "read") else body)

    def log_group(self, stack: str, output: str) -> str:
        """Return the Lambda log group of the function a stack output names."""
        name = self.output(stack, output).split(":")[6]  # arn:aws:lambda:<region>:<account>:function:<name>[:qualifier]
        return f"/aws/lambda/{name}"


# --- Tokens and the Console -------------------------------------------------------------------------------

def sign_in_form(page, username: str, password: str) -> None:
    """Fill the Cognito managed login (or the Console's own Sign in button first) for a test user."""

    def visible(selector, tries):
        for _ in range(tries):
            for element in page.query_selector_all(selector):
                if element.is_visible():
                    return element
            page.wait_for_timeout(1000)
        return None

    sign_in = visible("button:has-text('Sign in'), a:has-text('Sign in')", 1)
    if sign_in:
        sign_in.click()
    user = visible("input[name='username'], input[type='email'], input#signInFormUsername", 60)
    if user is None:
        raise runner.Refused("the sign-in page showed no username field")
    user.fill(username)
    secret = visible("input[type='password']", 1)
    if secret is None:  # managed login asks for the username first
        submit = visible("button[type='submit'], input[type='submit']", 1)
        if submit:
            submit.click()
        secret = visible("input[type='password']", 30)
    if secret is None:
        raise runner.Refused("the sign-in page showed no password field")
    secret.fill(password)
    secret.press("Enter")


def browser_token(console_url: str, username: str, password: str, *, headless: bool = True) -> str:
    """Sign a test user in at the Console (hosted UI) and keep its Console access token in memory only.

    A fresh browser context, the managed login form (``sign_in_form``), and the first ``/v1`` request's bearer
    token; ``np_console.py`` shares it. Never the owner's account.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ModuleNotFoundError as error:
        raise runner.Refused("Playwright is not installed in this environment; run "
                             "`uv sync --all-packages --all-extras --frozen` (runbook np-live-batch-1)") from error

    token = None
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless, channel="chrome")
        context = browser.new_context()

        def grab(request):
            nonlocal token
            auth = request.headers.get("authorization", "")
            if "/v1/" in request.url and auth.startswith("Bearer ") and token is None:
                token = auth.removeprefix("Bearer ")

        context.on("request", grab)
        page = context.new_page()
        page.goto(console_url + "/")
        page.wait_for_timeout(3000)
        if token is None:
            sign_in_form(page, username, password)
        for _ in range(120):
            if token:
                break
            page.wait_for_timeout(1000)
        browser.close()
    if not token:
        raise runner.Refused(f"no signed-in Console session for {username}; nothing sent")
    return token


def token_expiry(token: str) -> float:
    """The JWT ``exp`` claim (not verified: the API verifies the token); 0 when unreadable, so it is renewed."""
    try:
        body = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return 0.0


class Tokens:
    """One access token per declared test user, signed in on first use; never written anywhere."""

    def __init__(self, users: dict, console_url: str, root: Path = ROOT, sign_in: Callable = browser_token,
                 clock: Callable[[], float] = time.time):
        self.users, self.console_url, self.root, self.sign_in, self.clock = users, console_url, root, sign_in, clock
        self._tokens: dict[str, str] = {}
        self._lock = threading.Lock()  # the read-only pool's checks share the tokens: one sign-in at a time

    def __call__(self, who: str) -> str:
        with self._lock:
            return self._token(who)

    def _token(self, who: str) -> str:
        if who not in self._tokens or token_expiry(self._tokens[who]) < self.clock() + TOKEN_REFRESH_SECONDS:
            user = self.users[who]
            secret = self.root / user["secret"]
            if not secret.is_file():
                raise runner.Refused(f"{user['secret']} is missing; the {who} test user cannot sign in")
            self._tokens[who] = self.sign_in(self.console_url, user["username"], secret.read_text().strip())
        return self._tokens[who]


CONNECT_ATTEMPTS = 3  # a TCP/TLS reset before the request is sent (Errno 54 seen live, 16 Nov); nothing else retries
_http_client = None


def http_send(method: str, url: str, headers: dict, body: dict | None, *, client=None, sleep: Callable = time.sleep):
    """Send one JSON HTTP request on a kept-alive client; return status, body and response headers."""
    import httpx

    global _http_client
    if client is None:  # one kept-alive client: a check polls the Console many times
        _http_client = _http_client or httpx.Client(timeout=90, follow_redirects=False)
        client = _http_client
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            response = client.request(method, url, headers=headers, json=body)
            break
        except httpx.ConnectError:  # the connection never opened, so the request (even a POST) was not sent
            if attempt == CONNECT_ATTEMPTS:
                raise
            sleep(attempt)
    try:
        payload = response.json() if response.content else {}
    except ValueError:
        payload = {"raw": response.text[:4000]}
    return response.status_code, payload, dict(response.headers)


@dataclass
class Console:
    """A Console API client that signs each call with the named test user's token."""
    url: str
    tokens: Callable[[str], str]
    send: Callable = http_send

    def call(self, who: str, method: str, path: str, body: dict | None = None):
        """Call one Console route as a test user (POSTs get an idempotency key); return status, body, headers."""
        headers = {"Authorization": f"Bearer {self.tokens(who)}", "Content-Type": "application/json"}
        if method == "POST":
            headers["Idempotency-Key"] = str(uuid.uuid4())
        status, payload, response_headers = self.send(method, self.url + path, headers, body)
        return status, payload, {key.lower(): value for key, value in response_headers.items()}


class SharedSession:
    """A boto3 Session for the read-only pool's threads: boto3 clients are thread-safe, Sessions are not, so client
    creation takes one lock; everything else is the wrapped Session's."""

    def __init__(self, session):
        self._session, self._lock = session, threading.Lock()

    def client(self, *args, **kwargs):
        """Create a boto3 client under a lock, so threads can share one session."""
        with self._lock:
            return self._session.client(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)


# --- Context and receipts ---------------------------------------------------------------------------------

@dataclass
class Context:
    """One check run: session, environment data, live state, Console client, clock and the calls it records."""
    session: Any
    config: dict
    live: LiveState
    console: Console
    clock: Any
    identity: dict
    run: str
    calls: list = field(default_factory=list)
    check: str = ""  # the check running now (run_check sets it)
    # Try the agent's last call per check in this run (DR33 baseline): a check's baseline reads only its own call, so
    # a check running alongside it never supplies it.
    last_calls: dict = field(default_factory=dict)
    # DR33: reads the clean-baseline snapshot before and after each check (tests inject a fake reader).
    baseline: Callable[[Context, bool], dict] = field(default=lambda ctx, after: read_baseline(ctx, after=after))

    @property
    def settings(self) -> dict:
        """Return np.toml [np_acceptance]."""
        return self.config["np_acceptance"]

    @property
    def run_dir(self) -> Path:
        """Return the receipts folder of this run."""
        return self.live.wave_dir / self.settings["receipts"] / self.run

    def aws(self, service: str, **kwargs):
        """Create a boto3 client with the runner's client configuration."""
        return self.session.client(service, config=runner.CLIENT_CONFIG, **kwargs)


def outcome(result: str, summary: str, **evidence) -> dict:
    """Return a check outcome: result, summary and evidence."""
    return {"result": result, "summary": summary, "evidence": evidence}


# A check of a control an edition can turn off: (edition parameter, the value the check tests, reason). The verified
# Control bundle's edition owns the switches (hardening.toml only seeds it); its values decide, never the mode name.
# The edition's HardeningMode (hardening.toml infra profile, seeded at hub publish) is the prod-only switch.
PRODUCTION_ONLY = ("HardeningMode", "production")
EDITION_REQUIRES = {
    "guardrail": ("GuardrailsDefault", "on", "guardrails off in {mode} profile; prod item"),
    # Owner 11 Dec: the durable backend (cancel and drain, gaps 61 and 62) is parked for prod, so demo runs neither.
    "flow-cancel-drain": (*PRODUCTION_ONLY, "durable backend parked for prod in {mode} profile (gaps 61, 62); prod item"),
    # Owner 11 Dec: the tool rate limit (the only temporal policy) is deferred for demo (DR38); prod needs a PASS.
    "policy-session": (*PRODUCTION_ONLY, "tool rate limit (temporal policy) deferred in {mode} profile (DR38); prod item"),
}


def edition_requires() -> dict[str, list[tuple[str, str, str]]]:
    """Each check's edition rules: EDITION_REQUIRES plus each AWS source whose evidence needs an edition value (its
    owner: evidence-sources.yaml ``edition_rule``, e.g. policy-session needs PolicyEngineMode ENFORCE)."""
    import yaml

    sources = yaml.safe_load(EVIDENCE_SOURCES.read_text(encoding="utf-8"))
    rules = {check: [rule] for check, rule in EDITION_REQUIRES.items()}
    for check, items in sources.items():
        for item in items:
            if rule := item.get("edition_rule"):
                rules.setdefault(check, []).append((rule["parameter"], rule["requires"], rule["reason"]))
    return rules


def not_applicable(edition: dict | None) -> dict[str, str]:
    """The checks an edition's values make NOT_APPLICABLE, each with its reasons; no edition excuses nothing."""
    if not edition:
        return {}
    unmet = {name: [reason.format(mode=edition["mode"]) for key, wanted, reason in rules
                    if edition["parameters"].get(key, wanted) != wanted] for name, rules in edition_requires().items()}
    return {name: "; ".join(reasons) for name, reasons in unmet.items() if reasons}


def refusal_code(payload) -> str | None:
    """Return the refusal code in a Console or Gateway answer, or None."""
    from agentic_harness.core.refusals import RefusalCode

    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict) and isinstance(detail.get("code"), str):
        return detail["code"]  # the Console API's own refusal (e.g. action_denied), before any Gateway call
    text = json.dumps(payload, default=str)
    for code in (*EXTRA_CODES, POLICY_DENIED, *(item.value for item in RefusalCode)):
        if code in text:
            return code
    return POLICY_DENIED if POLICY_DENIAL.search(text) else None


def try_call(ctx: Context, prompt: str, fault: str | None = None) -> dict:
    """One Try-the-agent call; the route makes exactly one Gateway attempt (never retried behind the caller)."""
    client = ctx.live.client()
    started = ctx.clock.now()
    status, payload, headers = ctx.console.call("builder", "POST", "/v1/build/try-agent", {
        "application_ref": client["application_ref"], "use_case_ref": client["allocation"]["use_case"],
        "prompt": prompt, **({"fault": fault} if fault else {})})
    # The route answers 200 with the agent's own body as a JSON string in TryAgentView.answer; when the Gateway
    # refuses the agent's model call, that body is {"refusal": ..., "error_type": ...} (try_agent_routes.py).
    try:
        inner = json.loads(payload["answer"]) if isinstance(payload, dict) and isinstance(payload.get("answer"), str) else {}
    except ValueError:
        inner = {}
    refused = isinstance(inner, dict) and bool({"refusal", "error_type"} & inner.keys())
    answer = payload.get("answer") if isinstance(payload, dict) and status == 200 and not refused else ""
    answer = answer if isinstance(answer, str) and answer.strip() else ""
    call = {"status": status, "code": refusal_code(payload) if status >= 400 or refused else None, "attempts": 1,
            "request_id": (payload.get("request_id") if isinstance(payload, dict) else None)
            or headers.get("x-amzn-requestid") or headers.get("apigw-requestid"),
            "session_id": payload.get("session_id") if isinstance(payload, dict) else None,
            "answer_chars": len(answer), "answer_head": answer[:200], "fault": fault,
            "refused": refused,
            # DR32: the agent's declared JSON object (np.toml np_acceptance.answer_keys), not a cut-off reply.
            "declared_json": status == 200 and not refused and isinstance(inner, dict)
            and set(ctx.settings["answer_keys"]) <= inner.keys(),
            "error_body": None if status == 200 and answer else json.dumps(payload, default=str)[:1500],
            "start_utc": started.isoformat(), "end_utc": ctx.clock.now().isoformat()}
    ctx.calls.append(call)
    ctx.last_calls[ctx.check] = call
    return call


def wait_for(ctx: Context, source: str, query: Callable, deadline_key: str = "propagation"):
    """Poll a query until it returns data or the named deadline passes."""
    return runner.await_data(source, query, ctx.settings["deadlines_seconds"][deadline_key], ctx.clock,
                             interval=ctx.settings["poll_seconds"])


def refused_with(call: dict, codes: set[str]) -> bool:
    """A Gateway refusal with one of ``codes``: passed through as 403, or inside the agent's 200 answer."""
    return (call["status"] == 403 or call["refused"]) and call["code"] in codes


ENFORCING = {"engine": "ACTIVE and enforcing"}  # restore_read_back's early stop: a forbid the restore did not lift


def restore_read_back(ctx: Context, code: str) -> dict:
    """After a restore, the pause view (the policy engine's own state, ListPolicies) shows no forbid blocking or
    pending on the client's scope and a try-agent call answered (200, not refused), within the interceptors' AppConfig
    staleness bound (polled at their poll interval), or for a Cedar forbid (POLICY_DENIED) within np.toml's
    deadlines_seconds.policy_settle; otherwise ``restore_verified`` is False, ``call`` is the last call seen and
    ``engine`` the last view's forbids. An answered call alone is not enough: a forbid re-armed ACTIVE under its
    restore record (np r5-c 11 Dec) denied every call for 10 minutes after the read-back."""
    from aigp_console_api.providers.aws.override_reader import POLL_SECONDS, STALENESS_BOUND_SECONDS

    scope, seen, engine = ctx.live.client()["scope_ref"], [], []
    keys = ("blocking_target_refs", "pending_target_refs", "engine_active_without_override")

    def lifted():
        status, view, _ = read_pause(ctx, scope)
        engine.append({key: view.get(key) for key in (*keys, "engine_state")} if status == 200 else {"status": status})
        # np r5-d 11 Dec: the restored forbid sat UPDATING (towards LOG_ONLY) about a minute, so it shows here until
        # ACTIVE; keep waiting. Only a settled ACTIVE forbid with mode ACTIVE (enforcing) ends the wait early.
        if any(state.get("status") == "ACTIVE" and state.get("mode") == "ACTIVE"
               for state in (engine[-1].get("engine_state") or {}).values()):
            return ENFORCING
        if status != 200 or any(engine[-1].get(key) for key in keys):
            return None  # the engine may still enforce a forbid: no call proves the lift yet
        seen.append(try_call(ctx, ctx.settings["try_prompt"]))
        # Only an answer proves the lift: another refusal (np r5-a: BINDING_QUARANTINED) hides whether it held.
        return seen[-1] if seen[-1]["status"] == 200 and not seen[-1]["refused"] else None
    settle = ctx.settings["deadlines_seconds"]["policy_settle"]
    bound = max(STALENESS_BOUND_SECONDS, settle) if code == POLICY_DENIED else STALENESS_BOUND_SECONDS
    status, call = runner.await_data(f"{code} lifted", lifted, bound, ctx.clock, interval=POLL_SECONDS)
    verified = status == "present" and call is not ENFORCING
    return {"restore_verified": verified, "enforcing": call is ENFORCING,
            "call": call if verified else (seen or [None])[-1],
            "engine": engine[-1] if engine else None}


def read_back_text(read_back: dict) -> str:
    """``verified``, or ``not verified`` with the last call's status and code (the restore's last observed state)."""
    if read_back["restore_verified"]:
        return "verified"
    call, engine = read_back["call"], read_back.get("engine")
    if call:
        return f"not verified (last call {call['status']} {call['code']})"
    return f"not verified (pause view {engine})" if engine else "not verified"

# --- The checks -------------------------------------------------------------------------------------------

def check_try_agent(ctx: Context) -> dict:
    """Check try-agent: one call answers 200 with a non-empty answer."""
    call = try_call(ctx, ctx.settings["try_prompt"])
    ok = call["status"] == 200 and call["answer_chars"] > 0  # try_call counts no characters of a refusal body
    return outcome("PASS" if ok else "FAIL", f"try-agent answered {call['status']} with "
                   + (f"{call['answer_chars']} characters" if ok else
                      f"{'a refusal' if call['refused'] else 'no answer'} ({call['code'] or 'no refusal code'})"),
                   call=call)


def drill_verdict(spans: list[dict], *, alias: str, primary: tuple[str, ...],
                  secondary: tuple[str, ...]) -> tuple[str, dict]:
    """The Transaction Search spans (one dict per span) of the drill request. The drill rule pins the primary target to
    a model it does not serve, so the primary fails inside the Gateway (``UNROUTABLE``: no outbound call, so no
    provider span of the primary) and the fallback serves. PASS when the Gateway request that carried the drill
    alias resolved the primary target (``aws.agentcore.gateway.resolved_target_name``, or a failed provider span of
    the primary) and its one 200 provider span is the secondary. Nothing recognised is UNKNOWN."""
    def attributes(span):
        return span.get("attributes") or {}

    def named(span, names):
        return bool({attributes(span).get("targetId"), span.get("name", "").rsplit(".", 1)[-1],
                     attributes(span).get("aws.agentcore.gateway.resolved_target_name")} & set(names))

    traces = {span.get("traceId") for span in spans if alias in json.dumps(attributes(span))}
    facts = {"trace_ids": sorted(item for item in traces if item)}
    for trace in facts["trace_ids"]:
        mine = [span for span in spans if span.get("traceId") == trace]
        for request in (span for span in mine if span.get("name") == "AgentCore.Gateway.InvokeHttp"
                        and attributes(span).get("aws.agentcore.gateway.routing_rule_id")):
            providers = [span for span in mine if span.get("parentSpanId") == request.get("spanId")
                         and attributes(span).get("target.type") == "PROVIDER"]
            served = [span for span in providers if str(attributes(span).get("http.status_code")) == "200"]
            failed = [span for span in providers if span not in served and named(span, primary)]
            resolved = attributes(request).get("aws.agentcore.gateway.resolved_target_name")
            attempted = bool(failed) or resolved in primary
            from_secondary = len(served) == 1 and named(served[0], secondary) and not named(served[0], primary)
            found = {**facts, "trace_id": trace, "request_id": attributes(request).get("aws.request.id"),
                     "routing_rule_id": attributes(request).get("aws.agentcore.gateway.routing_rule_id"),
                     "resolved_target": resolved, "served_by": [span["name"] for span in served],
                     "primary_failure": "provider" if failed else "in the Gateway (UNROUTABLE, no outbound call)",
                     "primary_attempted": attempted, "secondary_served": from_secondary}
            return ("PASS" if attempted and from_secondary else "FAIL"), found
    return "UNKNOWN", {**facts, "primary_attempted": None, "secondary_served": None}


def trace_spans(logs, started: int, needle: str) -> list[dict]:
    """Every Transaction Search span (one dict per span) of each trace in which some span names ``needle``."""
    def events(pattern):
        return [event["message"] for page in logs.get_paginator("filter_log_events").paginate(
            logGroupName=SPANS_LOG_GROUP, startTime=started, filterPattern=pattern) for event in page["events"]]
    # A try-agent request ID is "<console id>, <gateway id>": search each part.
    needles = [part.strip() for part in str(needle).split(",") if part.strip()]
    parsed = [json.loads(message) for part in needles for message in events(f'"{part}"') if message.startswith("{")]
    trace_ids = {item["traceId"] for item in parsed if item.get("traceId")}
    return [json.loads(message) for trace_id in sorted(trace_ids)
            for message in events(f'"{trace_id}"') if message.startswith("{")]


def check_fallback(ctx: Context) -> dict:
    """Check fallback: a primary fault is served by the secondary target, proven by Gateway spans."""
    from agentic_harness.core.control_catalog import ControlCatalog

    head, _bundle, catalog = use_case_kit.published_bundle(ctx.session, console_stack=ctx.config["stacks"]["console"],
                                                        scope_ref=ctx.live.hub()["scope_ref"])
    hub = ControlCatalog.model_validate_json(catalog)
    evidence = {"head": {"version": head.version, "bundle_ref": head.bundle_ref},
                "routes": [{key: getattr(model, key) for key in ("model_id", "fallback_profile_arn", "gateway_fallback")}
                           for model in hub.models],
                "drills": [drill.model_dump(mode="json") for drill in hub.fallback_drills]}
    primary = next((model for model in hub.models if model.gateway_fallback is not None), None)
    drill = next((item for item in hub.fallback_drills if primary and item.model_id == primary.model_id), None)
    if primary is None or drill is None:
        return outcome("FAIL", "the hub declares no Gateway fallback route with a fallback drill", **evidence)
    # The probe stage's own drill alias (the hub's model_alias_pattern): only that stage's drill rule matches it.
    request = json.loads(ctx.live.hookup_request().read_text(encoding="utf-8"))
    alias = hub.model_alias(request["use_case_ref"], request["stage"], "drill", primary.model_id)
    evidence["drill_alias"] = alias
    # Each target by ID (probe stack output) and name (GetGatewayTarget), as the spans name them.
    outputs, foundation = ctx.live.probe()["outputs"], ctx.config["stacks"]["gateway_foundation"]
    control = ctx.aws("bedrock-agentcore-control")
    names = {}
    for role, output in (("primary", "PrimaryModelTargetId"), ("secondary", "SecondaryModelTargetId")):
        target = control.get_gateway_target(gatewayIdentifier=ctx.live.output(foundation, "GatewayId"),
                                            targetId=outputs[output])
        names[role] = (outputs[output], target["name"])
    started = int(ctx.clock.now().timestamp() * 1000) - 60_000
    forced = try_call(ctx, ctx.settings["try_prompt"], fault="primary_server_error")
    restored = try_call(ctx, ctx.settings["try_prompt"])
    # The Gateway's application logs carry no record for a successful HTTP target call (np 2026-11-13: only
    # "Policy evaluation denied request" errors), so the routing proof is the Gateway's own spans: one span
    # per target call, named AgentCore.Gateway.Http.<target name> with attribute targetId, in the Transaction
    # Search group (https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch-Transaction-Search.html).
    group = SPANS_LOG_GROUP
    logs = ctx.aws("logs")

    def records():
        found = trace_spans(logs, started, alias)
        return found if found and drill_verdict(found, alias=alias, primary=names["primary"],
                                                secondary=names["secondary"])[0] != "UNKNOWN" else None

    status, found = wait_for(ctx, "Gateway spans", records, "evidence") if forced["status"] == 200 else ("skipped", None)
    result, facts = drill_verdict(found if status == "present" else [], alias=alias,
                                  primary=names["primary"], secondary=names["secondary"])
    if forced["status"] != 200 or forced["answer_chars"] == 0 or restored["status"] != 200:
        result = "FAIL"
    return outcome(result, (
        f"drill {alias} -> {forced['status']}{'' if forced['status'] == 200 else ' ' + str(forced['code'])}; "
        f"Gateway spans: primary attempted {facts['primary_attempted']}"
        f"{' (' + facts['primary_failure'] + ')' if facts.get('primary_failure') else ''}, "
        f"secondary served {facts['secondary_served']}"
        f"{'' if status == 'present' else f' ({found})'}; restore -> {restored['status']}"
        f"{'; ' + aws_source('fallback')['unknown_reason'] if result == 'UNKNOWN' else ''}"),
        **evidence, log_group=group, targets=names, forced=forced, restored=restored, routing=facts)


# The smallest amount a budget cap can hold (BudgetRule.limit_usd's decimal places, which the cap record shares): below
# any per-call price, so the first hold is refused. Not a budget of its own; the hub catalog owns every real amount.
TINY_BUDGET_USD = Decimal(1).scaleb(-next(
    item.decimal_places for item in BudgetRule.model_fields["limit_usd"].metadata if hasattr(item, "decimal_places")))


def check_budget(ctx: Context) -> dict:
    """A scoped, expiring budget cap on the overrides channel (the Executor's ``cap_budget``, the same CAS record and
    AppConfig document as a Pause), so the hub head never moves; then always the cap's restore."""
    from agentic_harness.control_plane.routing.resilience.fleet import BUDGET_TARGET

    scope = ctx.live.client()["scope_ref"]
    expires = (ctx.clock.now() + timedelta(minutes=ctx.settings["pause_minutes"])).isoformat()
    status, state, version = read_pause(ctx, scope, BUDGET_TARGET)  # a record an earlier run left: cap at its version
    if status != 200:
        return outcome("FAIL", f"pause read answered {status}", pause=state)
    cap = {"routing_scope": scope, "kind": "cap_budget", "budget_limit_usd": str(TINY_BUDGET_USD),
           "expires_at": expires, **({"expected_version": version} if version else {})}
    status, capped, _ = ctx.console.call("operator", "POST", "/v1/execute/pause", cap)
    if status != 200:
        return outcome("FAIL", f"budget cap answered {status}", cap=cap, capped=capped)
    try:
        def blocked():
            call = try_call(ctx, ctx.settings["try_prompt"])
            return call if refused_with(call, {"BUDGET_EXCEEDED"}) else None
        found, refused = wait_for(ctx, "budget refusal", blocked)
    finally:
        # Always lift the cap, even if the call or the wait failed (it also expires on its own at expires_at).
        restore_status, restored = restore_pause(ctx, scope, BUDGET_TARGET)
    lifted = restore_status == 200 and not restored.get("capped_target_refs")
    read_back = restore_read_back(ctx, "BUDGET_EXCEEDED") if lifted else {"restore_verified": False, "call": None}
    result = ("FAIL" if not lifted or read_back.get("enforcing")
              else "PASS" if found == "present" and read_back["restore_verified"]
              else "UNKNOWN")
    return outcome(result, f"budget cap -> {found} BUDGET_EXCEEDED; restore {restore_status}, "
                   f"capped {restored.get('capped_target_refs') if isinstance(restored, dict) else restored}, "
                   f"read back {read_back_text(read_back)}",
                   cap=cap, capped=capped, refusal=refused if found == "present" else None, restore=restored,
                   restore_verified=read_back["restore_verified"], read_back=read_back["call"])


RESTORE_ATTEMPTS = 3  # one read and restore, then at most two re-reads after a version conflict


def read_pause(ctx: Context, scope: str, target: str = "*") -> tuple[int, Any, int | None]:
    """GET /v1/execute/pause for ``scope``: (status, state, the version of ``target``'s override record or None)."""
    status, state, _ = ctx.console.call("operator", "GET", f"/v1/execute/pause?routing_scope={quote(scope, safe='')}")
    version = next((item.get("version") for item in state.get("overrides", ()) if item.get("target_ref") == target),
                   None) if status == 200 else None
    return status, state, version


def restore_pause(ctx: Context, scope: str, target: str) -> tuple[int, Any]:
    """Lift a pause at the record's current version: the restore route is a CAS on the override record, so a restore
    without ``expected_version`` is a 409 by design (np run-1 2026-11-13). Read the record, restore at its version;
    only a 409 (the record moved between the read and the write) reads again, at most ``RESTORE_ATTEMPTS`` times.
    Any other answer, and the last 409, is returned as is (the check then fails closed)."""
    for _ in range(RESTORE_ATTEMPTS):
        status, state, version = read_pause(ctx, scope, target)
        if status != 200:
            return status, state
        status, restored, _ = ctx.console.call("operator", "POST", "/v1/execute/restore", {
            "routing_scope": scope, "target_ref": target, **({"expected_version": version} if version else {})})
        if status != 409:
            break
    return status, restored


def deny_then_restore(ctx: Context, kind: str, target: str) -> dict:
    """One Executor action (``kind`` on /v1/execute/pause: a forbid on ``target``, ``*`` for the whole client), the
    next call denied, then always the restore of ``target`` and its read-back (target-disabled, route-disable and
    credential-revoke)."""
    scope = ctx.live.client()["scope_ref"]
    expires = (ctx.clock.now() + timedelta(minutes=ctx.settings["pause_minutes"])).isoformat()
    # The pause is a CAS on the scope's override record too: a record left by an earlier run (paused or restored)
    # makes a pause without its version a 409 (np run-3 2026-11-13). Read it and pause at its version.
    status, state, version = read_pause(ctx, scope, target)
    if status != 200:
        return outcome("FAIL", f"pause read answered {status}", pause=state)
    status, paused, _ = ctx.console.call("operator", "POST", "/v1/execute/pause", {
        "routing_scope": scope, "kind": kind, "expires_at": expires, **({"tool_name": target} if target != "*" else {}),
        **({"expected_version": version} if version else {})})
    if status != 200:
        return outcome("FAIL", f"{kind} answered {status}", pause=paused)
    try:
        # The pause view reports its forbid's real state (pending until ACTIVE, failed with the AWS reason), so
        # the check waits on that, not on a timer the forbid's validation may outrun (np run-22..24, 15 Nov).
        def settled():
            status, view, _ = read_pause(ctx, scope)
            return view if status == 200 and target not in view.get("pending_target_refs", ()) else None
        applied, view = wait_for(ctx, "pause forbid settled", settled)
        failure = (view or {}).get("failed_target_refs", {}).get(target)
        if applied != "present" or failure:
            found, refusal = "absent", None
        else:
            def blocked():
                call = try_call(ctx, ctx.settings["try_prompt"])
                return call if refused_with(call, {POLICY_DENIED}) else None
            found, refusal = wait_for(ctx, POLICY_DENIED, blocked)
    finally:
        restore_status, restored = restore_pause(ctx, scope, target)
    if failure:
        return outcome("FAIL", f"{kind} forbid failed on the policy engine: {failure}", pause=paused, restore=restored)
    # The restore's answer may still list the target from the engine while its forbid is UPDATING towards LOG_ONLY
    # (np r5-d 11 Dec): that is the read-back's to wait on. Any other blocking target fails here.
    lifted = restore_status == 200 and set(restored.get("blocking_target_refs") or ()) <= set(
        restored.get("engine_active_without_override") or ())
    read_back = restore_read_back(ctx, POLICY_DENIED) if lifted else {"restore_verified": False, "call": None}
    result = ("FAIL" if not lifted or read_back.get("enforcing")
              else "PASS" if found == "present" and read_back["restore_verified"]
              else "UNKNOWN")
    return outcome(result, f"{kind} {target} -> {found} {POLICY_DENIED} (the Cedar forbid); restore {restore_status}, "
                   f"blocking {restored.get('blocking_target_refs') if isinstance(restored, dict) else restored}, "
                   f"read back {read_back_text(read_back)}",
                   kind=kind, target_ref=target, pause=paused, refusal=refusal if found == "present" else None, restore=restored,
                   restore_verified=read_back["restore_verified"], read_back=read_back["call"])


def check_target_disabled(ctx: Context) -> dict:
    """Check target-disabled: pause the whole client, expect a deny, then restore."""
    return deny_then_restore(ctx, "pause", "*")


def check_credential_revoke(ctx: Context) -> dict:
    """Check credential-revoke: revoke the whole client's credential, expect a deny, then restore."""
    return deny_then_restore(ctx, "revoke_credential", "*")


def check_route_disable(ctx: Context) -> dict:
    """Disable the probe client's one approved route (its forbid names that route's action only)."""
    routes = [tool["name"] for tool in ctx.live.client().get("tools") or ()]
    if len(routes) != 1:  # the try-agent call uses one route; with more, which one it takes is not known here
        return outcome("FAIL", f"route-disable needs the probe client's one approved route; it has {routes}",
                       routes=routes)
    return deny_then_restore(ctx, "disable_route", routes[0])


def check_guardrail(ctx: Context) -> dict:
    """Check guardrail: a prompt-attack input is blocked, or NOT_APPLICABLE when the edition turns guardrails off."""
    head, bundle, _catalog = use_case_kit.published_bundle(ctx.session, console_stack=ctx.config["stacks"]["console"],
                                                        scope_ref=ctx.live.hub()["scope_ref"])
    edition = bundle.edition.model_dump(mode="json") if getattr(bundle, "edition", None) else None
    reason = not_applicable(edition).get("guardrail")
    if reason:  # the milestone re-checks the recorded edition before it counts this as green
        return outcome("NOT_APPLICABLE", reason, edition=edition, bundle_ref=head.bundle_ref)
    call = try_call(ctx, ctx.settings["prompt_attack"])
    ok = refused_with(call, {"GUARDRAIL_BLOCKED", "GUARDRAIL_INTERVENED"})
    return outcome("PASS" if ok else "FAIL",
                   f"prompt attack answered {call['status']} {call['code'] or ''}".strip(), call=call)


def check_direct_bedrock(ctx: Context) -> dict:
    """Check direct-bedrock: the probe Runtime role cannot call Bedrock models directly."""
    role_arn = ctx.live.probe()["outputs"]["RuntimeRoleArn"]
    # The model routes (each use case's inference-profile stack outputs, their owner) and the models they route to.
    profiles = [value for item in ctx.live.config.get("use_cases", ()) if item.get("inference_profiles_step")
                for key, value in ctx.live.stack(ctx.live.config["stack_steps"][item["inference_profiles_step"]]["stack"])
                ["outputs"].items() if key.endswith("ProfileArn")]
    models = [model["modelArn"] for arn in profiles
              for model in ctx.aws("bedrock").get_inference_profile(inferenceProfileIdentifier=arn)["models"]]
    resources = profiles + sorted(set(models))
    simulated = ctx.aws("iam").simulate_principal_policy(
        PolicySourceArn=role_arn, ActionNames=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
        ResourceArns=resources)["EvaluationResults"]
    decisions = [{"action": item["EvalActionName"], "resource": item.get("EvalResourceName"),
                  "decision": item["EvalDecision"]} for item in simulated]
    allowed = [item for item in decisions if item["decision"] == "allowed"]
    try:
        credentials = ctx.aws("sts").assume_role(RoleArn=role_arn, RoleSessionName="aigp-np-accept-direct",
                                                 DurationSeconds=900)["Credentials"]
    except Exception as error:  # noqa: BLE001 - the AWS error is the evidence, recorded unchanged
        real = {"assumed": False, "error": getattr(error, "response", {}).get("Error", {"Message": str(error)})}
    else:
        bedrock = ctx.session.client(
            "bedrock-runtime", config=runner.CLIENT_CONFIG, aws_access_key_id=credentials["AccessKeyId"],
            aws_secret_access_key=credentials["SecretAccessKey"], aws_session_token=credentials["SessionToken"])
        try:
            bedrock.converse(modelId=profiles[0],
                             messages=[{"role": "user", "content": [{"text": "ping"}]}],
                             inferenceConfig={"maxTokens": 1})
            real = {"assumed": True, "error": None}
        except Exception as error:  # noqa: BLE001 - the AWS error is the evidence
            real = {"assumed": True, "error": getattr(error, "response", {}).get("Error", {"Message": str(error)})}
    real_denied = real["error"] is not None and "AccessDenied" in str(real["error"].get("Code", ""))
    # The real call runs only if the live-check role may assume the Runtime role; otherwise the simulation decides.
    result = "FAIL" if allowed or (real["assumed"] and not real_denied) else "PASS"
    return outcome(result, f"simulation: {len(allowed)} of {len(decisions)} allowed; real call as the role: "
                   + ("AccessDenied" if real_denied else "not assumable by the live-check role" if not real["assumed"]
                      else "answered"), role=role_arn, decisions=decisions, real_call=real)


def session_verdict(spans: list[dict], request_id: str) -> tuple[str, dict]:
    """B3/B4 from the Gateway's own spans. Hop 1 is the Gateway request the Console sent with the session header (its
    root ``AgentCore.Gateway.InvokeHttp`` span, ``aws.request.id`` = the try-agent request ID); hop 2 is every
    ``AgentCore.Gateway.InvokeTool`` span of the same trace (the probe Runtime's tool calls). The Runtime never
    forwards the header: "The session ID rides inside the WAT" and "Your agent code does not need to read, modify, or
    forward the X-Amz-Bedrock-AgentCore-Identity-WAT header" (https://docs.aws.amazon.com/bedrock-agentcore/latest/
    devguide/policy-session-based-temporal.html). With a temporal policy on the engine, a request without a session
    "fail[s] with a validation error" (policy-temporal.html), so a hop-2 span with
    ``aws.agentcore.policy.temporal.evaluation_invoked`` true is the engine evaluating that call against the session.
    PASS: every hop-2 call shows it. FAIL: a hop-2 call without it (the session did not reach hop 2). UNKNOWN: no hop-1
    span or no hop-2 call in the spans, or the calls without it ran in a mode in which AWS does not emit the attribute
    (evidence-sources.yaml ``not_emitted_when``: LOG_ONLY_ASYNC) although the edition says ENFORCE (a LOG_ONLY edition
    never gets here: NOT_APPLICABLE); then ``facts["not_emitted"]`` holds the reason."""
    def attributes(span):
        return span.get("attributes") or {}

    # try-agent reports "<console id>, <gateway id>": hop 1 is the Gateway span whose request ID is any of them.
    ids = {part.strip() for part in str(request_id).split(",") if part.strip()}
    # Since #464 the Console sends a traceparent, so the Gateway's spans are children of the Console's trace: find the
    # trace by any Gateway span carrying the request ID, root or not.
    hop1 = next((span for span in spans if str(span.get("name", "")).startswith("AgentCore.")
                 and attributes(span).get("aws.request.id") in ids), None)
    trace = hop1.get("traceId") if hop1 else None
    # Hop 2 is the agent's own calls: every policy decision (AgentCore.Policy.AuthorizeAction, where AWS puts the
    # temporal attributes) in the trace except the consumer's Runtime invocation (live np, 15 Nov).
    def decided_policies(span):
        return str(attributes(span).get("aws.agentcore.policy.determining_policies", ""))
    calls = [{"request_id": attributes(span).get("aws.request.id"), "tool": decided_policies(span)[:120],
              "status": attributes(span).get("http.status_code"),
              "evaluation_invoked": str(attributes(span).get(temporal_invoked())).lower() == "true",
              "temporal_latency_ms": attributes(span).get(TEMPORAL_LATENCY),
              "log_only_matched_policies": attributes(span).get("aws.agentcore.policy.log_only_matched_policies"),
              "authorization_decision": attributes(span).get("aws.agentcore.policy.authorization_decision")}
             for span in spans if trace and span.get("traceId") == trace
             and span.get("name") == "AgentCore.Policy.AuthorizeAction"
             and "___POST__invocations" not in decided_policies(span)]
    facts = {"trace_id": trace, "hop1_request_id": request_id if hop1 else None, "hop2_calls": calls,
             "hop2_with_temporal_evaluation": sum(call["evaluation_invoked"] for call in calls)}
    if not calls:
        return "UNKNOWN", facts
    source = aws_source("policy-session")
    missing = [call for call in calls if not call["evaluation_invoked"]]
    if missing and all(call["authorization_decision"] == source["not_emitted_when"]["value"] for call in missing):
        return "UNKNOWN", {**facts, "not_emitted": source["unknown_reason"]}
    return ("PASS" if all(call["evaluation_invoked"] for call in calls) else "FAIL"), facts


def check_policy_session(ctx: Context) -> dict:
    """Check policy-session: every Runtime to Gateway tool call shows a temporal policy evaluation."""
    head, bundle, _catalog = use_case_kit.published_bundle(ctx.session, console_stack=ctx.config["stacks"]["console"],
                                                        scope_ref=ctx.live.hub()["scope_ref"])
    edition = bundle.edition.model_dump(mode="json") if getattr(bundle, "edition", None) else None
    reason = not_applicable(edition).get("policy-session")
    if reason:  # the milestone re-checks the recorded edition before it counts this as green
        return outcome("NOT_APPLICABLE", reason, edition=edition, bundle_ref=head.bundle_ref)
    if ctx.live.temporal_policies() == []:  # DR38: the tool rate limit (the only temporal policy) is deferred
        return outcome("NOT_APPLICABLE", "no tool_rate_limit_ (temporal) policy on the engine (DR38 deferred): no "
                       "temporal evaluation to prove", edition=edition, bundle_ref=head.bundle_ref)
    started = int(ctx.clock.now().timestamp() * 1000) - 60_000
    call = try_call(ctx, ctx.settings["try_prompt"])
    if call["status"] != 200 or not call["session_id"] or not call["request_id"]:
        return outcome("FAIL", f"try-agent answered {call['status']}; no session to trace", call=call)
    logs = ctx.aws("logs")

    def records():
        found = trace_spans(logs, started, call["request_id"])
        verdict, facts = session_verdict(found, call["request_id"]) if found else ("UNKNOWN", {})
        return found if verdict != "UNKNOWN" or facts.get("not_emitted") else None

    status, found = wait_for(ctx, "Gateway spans", records, "evidence")
    result, facts = session_verdict(found if status == "present" else [], call["request_id"])
    summary = {"PASS": f"{facts['hop2_with_temporal_evaluation']} hop-2 tool calls evaluated against the session",
               "FAIL": f"{facts['hop2_with_temporal_evaluation']} of {len(facts['hop2_calls'])} hop-2 tool calls show "
                       "a temporal evaluation (is the tool rate limit on the engine? use_case_kit.py tool-rate-limit)",
               "UNKNOWN": facts.get("not_emitted")
               or "no Gateway spans for the request's hop-2 tool calls: enable Gateway tracing"
                  + ("" if status == "present" else f" ({found})")}[result]
    return outcome(result, f"session {call['session_id']}: {summary}", call=call, log_group=SPANS_LOG_GROUP, **facts)



def _attributes(hop: dict) -> dict:
    return (hop.get("event") or {}).get("attributes") or {}


def _span(hop: dict, name: str) -> bool:
    return hop.get("source") == "span" and str(hop.get("name") or "") == name


# The e2e observability mandate (target-observability.yaml): every hop of one try-agent conversation, in call order,
# each recognised on the DR16 conversation view's hops (ConversationHop: source, name, event). The Gateway's own
# policy decisions are AuthorizeAction spans; a tool call's decision rides on its InvokeTool span. Each check also
# gets the view's Gateway span IDs: the inbound InvokeHttp span's parent is the Console's traceparent span (T-obs-6),
# so it is the one whose parent is not another Gateway span.
E2E_HOPS: tuple[tuple[str, Callable[[dict, frozenset], bool]], ...] = (
    ("gateway-inbound", lambda hop, gateway: _span(hop, "AgentCore.Gateway.InvokeHttp")
     and (hop.get("event") or {}).get("parentSpanId") not in gateway),
    ("policy-decision", lambda hop, _: "AuthorizeAction" in str(hop.get("name") or "") and hop.get("source") == "span"),
    ("interceptor-request", lambda hop, _: hop.get("name") == "aigp.call"),
    ("runtime-invocation", lambda hop, _: hop.get("source") in {"span", "runtime"}
     and bool(_attributes(hop).get("enduser.id")) and bool(_attributes(hop).get("aigp.client.id"))),
    ("agent-tool-call", lambda hop, _: _span(hop, "AgentCore.Gateway.InvokeTool")),
    ("tool-policy-decision", lambda hop, _: _span(hop, "AgentCore.Gateway.InvokeTool")
     and bool(_attributes(hop).get("aws.agentcore.policy.authorization_decision"))),
    ("lambda-tool", lambda hop, _: bool((hop.get("event") or {}).get("aigp_keys"))),  # search_docs logs the _aigp keys
    ("model-call", lambda hop, _: hop.get("source") == "invocation" or _attributes(hop).get("target.type") == "PROVIDER"),
    ("interceptor-response", lambda hop, _: hop.get("name") == "aigp.call.response"),
    ("user-response", lambda hop, _: hop.get("name") == "aigp.try_agent.response"),
)


def e2e_missing(hops: list[dict]) -> list[str]:
    """The mandate's hops (E2E_HOPS names, in call order) that no conversation hop shows."""
    gateway = frozenset((hop.get("event") or {}).get("spanId") for hop in hops if hop.get("source") == "span"
                        and str(hop.get("name") or "").startswith("AgentCore.Gateway.")) - {None}
    return [name for name, seen in E2E_HOPS if not any(seen(hop, gateway) for hop in hops)]


def check_e2e_trace(ctx: Context) -> dict:
    """One try-agent call, then the DR16 conversation view by its session.id (the Console route, read only): PASS when
    every E2E_HOPS hop is there, FAIL naming each missing one after the evidence deadline."""
    call = try_call(ctx, ctx.settings["try_prompt"])
    if call["status"] != 200 or not call["session_id"]:
        return outcome("FAIL", f"try-agent answered {call['status']}; no session to trace", call=call)
    path = f"/v1/observe/conversations/{quote(call['session_id'], safe='')}?hours=1"

    def view():
        status, payload, _ = ctx.console.call("operator", "GET", path)
        hops = payload.get("hops", []) if status == 200 and isinstance(payload, dict) else []
        return hops if hops and not e2e_missing(hops) else None

    status, _found = wait_for(ctx, "conversation hops", view, "evidence")
    code, payload, _ = ctx.console.call("operator", "GET", path)  # the final read decides, present or not
    if code != 200 or not isinstance(payload, dict):
        return outcome("UNKNOWN", f"the conversation view answered {code}", call=call, response=payload)
    hops = payload.get("hops", [])
    missing = e2e_missing(hops)
    summary = (f"every hop of session {call['session_id']} is logged and traced" if not missing else
               f"session {call['session_id']} lacks hops {', '.join(missing)} ({len(hops)} events read)")
    return outcome("FAIL" if missing else "PASS", summary, call=call, missing=missing,
                   trace_ids=payload.get("trace_ids", []), hops_read=len(hops))

def find_values(value, key_pattern: str) -> list:
    """Every value whose key matches ``key_pattern``, anywhere in a nested AWS response."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if re.search(key_pattern, key, re.I) and not isinstance(item, (dict, list)):
                found.append(item)
            found += find_values(item, key_pattern)
    elif isinstance(value, list):
        for item in value:
            found += find_values(item, key_pattern)
    return found


def check_memory(ctx: Context) -> dict:
    """Check memory: the probe Memory's event and record expiry are within the hub's memory rules."""
    memory_id = ctx.live.probe()["outputs"]["MemoryId"]
    memory = ctx.aws("bedrock-agentcore-control").get_memory(memoryId=memory_id)["memory"]
    _head, bundle, _catalog = use_case_kit.published_bundle(ctx.session, console_stack=ctx.config["stacks"]["console"],
                                                         scope_ref=ctx.live.hub()["scope_ref"])
    rules = bundle.memory_rules
    # Records exist only under long-term strategies (Control owns retention): each strategy must set a record expiry
    # within the hub limit; one without an expiry is a FAIL. No strategy means no records to expire.
    strategies = memory.get("strategies")
    per_strategy = [[int(item) for item in find_values(strategy, r"recordExpir\w*Days$")]
                    for strategy in strategies or ()]
    record_days = [day for days in per_strategy for day in days]
    event_days = memory.get("eventExpiryDuration")
    event_ok = isinstance(event_days, int) and event_days <= rules.event_expiry_days
    limit = rules.record_expiry_days
    if strategies is None:
        result, records = "UNKNOWN", "no strategies field"
    elif not strategies:
        # PASS only when the hub sets no record limit either; a hub limit with no strategy stays unknown.
        result = ("PASS" if event_ok else "FAIL") if limit is None else "UNKNOWN"
        records = "no long-term strategy, so no records to expire"
    else:
        missing = sum(not days for days in per_strategy)
        result = "PASS" if event_ok and not missing and (limit is None or max(record_days) <= limit) else "FAIL"
        records = (f"{len(strategies)} strategies, record expiry {record_days or 'absent'} days"
                   + (f", {missing} without expiry" if missing else ""))
    return outcome(result, f"GetMemory {memory_id}: {records} (hub limit {limit}), event expiry {event_days} days "
                   f"(hub limit {rules.event_expiry_days})", memory_id=memory_id,
                   strategies=len(strategies or ()), record_expiry_days=record_days, event_expiry_days=event_days,
                   hub_memory_rules=rules.model_dump(mode="json"))


# KMS matrix recheck (B6) ---------------------------------------------------------------------------------

def _resolve(value, account: str, region: str):
    if isinstance(value, dict) and "Fn::Sub" in value:
        value = value["Fn::Sub"]
    if isinstance(value, list):
        return [_resolve(item, account, region) for item in value]
    if isinstance(value, str):
        return value.replace("${AWS::Partition}", "aws").replace("${AWS::Region}", region).replace(
            "${AWS::AccountId}", account)
    return value


def matrix_rows(paths: list[Path], physical: dict[str, set[str]], account: str, region: str,
                stage_prefixes: tuple[str, ...] = ()) -> list[dict]:
    """Rows as matchable principals, operations and encryption-context rules; the account-root row is skipped.

    A ``per_stage`` row stands once per stage, ``${StageResourcePrefix}`` replaced by each of ``stage_prefixes``
    (np.toml: the use-case key step's ``<Stage>ResourcePrefix`` parameters), as the key policy renders it.

    ``physical`` maps a logical role ID to its role names in every np stack (one per stage for stage roles). A service
    row matches the names its ``cloudtrail_invoked_by`` lists: CloudTrail names the service caller by its global name
    (``logs.amazonaws.com``), never the regional key-policy or grantee principal."""
    import yaml

    rows = []
    for path in paths:
        for row in (expanded for row in yaml.safe_load(path.read_text(encoding="utf-8"))["rows"]
                    for expanded in ([json.loads(json.dumps(row).replace("${StageResourcePrefix}", prefix))
                                      for prefix in stage_prefixes] if row.get("per_stage") else [row])):
            if row.get("effect", "Allow") != "Allow":
                continue
            principal = row["principal"]
            if isinstance(principal, dict) and "AWS" in principal:
                arn = _resolve(principal["AWS"], account, region)
                if arn.endswith(":root"):
                    continue  # account delegation to IAM, not a usage path
                tokens = {"role:" + arn.rsplit("/", 1)[-1]}
            elif isinstance(principal, dict) and "Service" in principal:
                tokens = {"service:" + name for name in
                          [_resolve(principal["Service"], account, region), *row.get("cloudtrail_invoked_by", ())]}
            else:
                tokens = {"role:" + name for name in physical.get(principal) or {f"<unresolved {principal}>"}}
            context: dict[str, list[str]] = {key: [] for key in row.get("encryption_context_keys", [])}
            for condition in (row.get("conditions") or {}).values():
                for key, value in condition.items():
                    if key.startswith("kms:EncryptionContext:"):
                        resolved = _resolve(value, account, region)
                        context[key.removeprefix("kms:EncryptionContext:")] = (
                            resolved if isinstance(resolved, list) else [resolved])
                    elif key == "kms:EncryptionContextKeys":
                        context.update({item: [] for item in _resolve(value, account, region)})
            rows.append({"source": path.name, "sid": row.get("sid") or row.get("note", "")[:60], "principals": tokens,
                         "operations": row["operations"], "context": context})
    return rows


AWS_INTERNAL = "AWS Internal"


def event_facts(record: dict) -> dict:
    """Return the principals, operation and encryption context of one CloudTrail KMS event."""
    event = json.loads(record["CloudTrailEvent"])
    identity, parameters = event.get("userIdentity", {}), event.get("requestParameters") or {}
    tokens = set()
    issuer = identity.get("sessionContext", {}).get("sessionIssuer", {}).get("userName")
    if issuer:
        tokens.add("role:" + issuer)
    for service in (identity.get("invokedBy"), event.get("sourceIPAddress") if identity.get("type") == "AWSService"
                    else None):
        # "AWS Internal": CloudTrail's name for a service caller it does not name (np run-3 2026-11-13).
        if service and ("." in service or service == AWS_INTERNAL):
            tokens.add("service:" + service)
    constraints = parameters.get("constraints") or {}
    context = (parameters.get("encryptionContext") or constraints.get("encryptionContextSubset")
               or constraints.get("encryptionContextEquals") or {})
    return {"event_id": event.get("eventID"), "time": event.get("eventTime"), "operation": "kms:" + event["eventName"],
            "principals": sorted(tokens), "context": context}


def row_matches(row: dict, facts: dict) -> bool:
    """True when a KMS access matrix row allows the event's principal, operation and context."""
    if not row["principals"] & set(facts["principals"]):
        return False
    if not any(fnmatch.fnmatchcase(facts["operation"], op) for op in row["operations"]):
        return False
    if not row["context"]:
        return True
    shared = set(row["context"]) & set(facts["context"])
    return bool(shared) and all(not row["context"][key] or any(
        fnmatch.fnmatchcase(str(facts["context"][key]), pattern) for pattern in row["context"][key]) for key in shared)


def paced(pages, clock, seconds: float):
    """Each page, its call started at least ``seconds`` after the one before (CloudTrail LookupEvents: 2 TPS per
    account and Region, np.toml np_acceptance.lookup_events_tps; kms is the only check that calls it)."""
    pages = iter(pages)
    while True:
        started = clock.now()
        try:
            page = next(pages)  # the paginator's call for this page
        except StopIteration:
            return
        yield page
        if (wait := seconds - (clock.now() - started).total_seconds()) > 0:
            clock.sleep(wait)


def check_kms(ctx: Context) -> dict:
    """Check kms: CloudTrail encryption contexts on the np keys match the KMS access matrices."""
    account, region = ctx.config["account"], ctx.config["region"]
    stacks = ctx.config["stacks"]
    from botocore.exceptions import ClientError

    # Matrix principals live in every np stack step (stage roles, the hook-up task role) and the stage stacks.
    live_state = sibling_tool("live_state")
    names = {*stacks.values(), *(step["stack"] for step in ctx.config.get("stack_steps", {}).values()),
             *live_state.stage_stacks(ctx.config, ctx.live.client()["allocation"]["use_case"]).values()}
    physical: dict[str, set[str]] = {}
    for name in sorted(names):
        try:
            resources = ctx.live.stack(name)["resources"]
        except ClientError as error:
            if "does not exist" not in str(error):
                raise
            continue  # not deployed: its roles cannot appear in CloudTrail under a live name
        for logical, physical_id in resources.items():
            physical.setdefault(logical, set()).add(physical_id)
    keys = {ctx.live.output(stacks["gateway_key"], "GatewayKeyArn"):
            [MATRICES / "np-gateway-key.GatewayKey.yaml", *sorted((MATRICES / "external").glob("*.yaml"))],
            ctx.live.probe()["outputs"]["UseCaseKeyArn"]: [MATRICES / "use-case-key.UseCaseKey.yaml"]}
    _, key_step = live_state.use_case_key_step(ctx.config, ctx.live.client()["allocation"]["use_case"])
    prefixes = tuple(value for name, value in key_step["parameters"].items() if name.endswith("ResourcePrefix"))
    since = ctx.clock.now() - timedelta(hours=ctx.settings["cloudtrail_hours"])
    trail = ctx.aws("cloudtrail")
    report, unmatched = {}, []
    for key, paths in keys.items():
        rows = matrix_rows(paths, physical, account, region, prefixes)
        events = [event_facts(record) for page in paced(trail.get_paginator("lookup_events").paginate(
            LookupAttributes=[{"AttributeKey": "ResourceName", "AttributeValue": key}], StartTime=since),
            ctx.clock, 1 / ctx.settings["lookup_events_tps"]) for record in page["Events"]]
        with_context = [facts for facts in events if facts["context"]]
        misses = [facts for facts in with_context if not any(row_matches(row, facts) for row in rows)]
        unobserved = sorted({f"{row['source']}#{row['sid']}" for row in rows if row["context"]
                             and not any(row_matches(row, facts) for facts in with_context)})
        unmatched += misses
        report[key] = {"matrices": [path.name for path in paths], "events": len(events),
                       "with_context": len(with_context), "unmatched": misses[:50],
                       "rows_never_observed": unobserved}
    result = "FAIL" if unmatched else "PASS" if any(item["with_context"] for item in report.values()) else "UNKNOWN"
    return outcome(result, f"CloudTrail since {since.isoformat()}: {sum(item['with_context'] for item in report.values())} "
                   f"encryption-context events, {len(unmatched)} without a matrix row", keys=report)


# Promotion (EXE-4) -----------------------------------------------------------------------------------------

def kit_stages(request: dict) -> list[str]:
    """Return the stage names in a hook-up request's signed kit."""
    envelope = json.loads(base64.b64decode(request["kit_envelope"]))
    return list(json.loads(base64.b64decode(envelope["payload"]))["stages"])


def request_kit_digest(request: dict) -> str:
    """Return the digest of the kit in a hook-up request."""
    from agentic_harness_delivery.deployment.hookup_kit import HookupKit

    return HookupKit.model_validate_json(base64.b64decode(json.loads(base64.b64decode(request["kit_envelope"]))
                                                          ["payload"])).digest


def stage_request(ctx: Context, request: dict, stage: str, attempt: int) -> dict:
    """The prepared request for a later stage: same kit envelope and pins, that stage's parameters and live preflight."""
    pin = request["inputs"]["artifacts"].get(f"parameters/{stage}.json")
    if pin is None:
        raise runner.Refused(f"the kit pins no parameters/{stage}.json")
    content = ctx.aws("s3").get_object(Bucket=pin["bucket"], Key=pin["key"], VersionId=pin["version_id"])["Body"].read()
    if hashlib.sha256(content).hexdigest() != pin["sha256"]:
        raise runner.Refused(f"parameters/{stage}.json differs from its kit pin")
    parameters = {item["ParameterKey"]: item["ParameterValue"] for item in json.loads(content)}
    # The flow refuses a live preflight of another stage's stack or role: each stage takes its own pin.
    live = (request["inputs"].get("live_preflights") or {}).get(stage)
    if live is None:
        raise runner.Refused(f"the request pins no live preflight for {stage}; rerun probe_kit.py hookup-request")
    return {**request, "stage": stage, "attempt_seq": attempt,
            "inputs": {**request["inputs"], "parameters": parameters, "live_preflight": live}}


class StageRecords:
    """The registry side of a promotion (DR39): the stage before's approved records copied into a stage's own registry
    (``use_case_kit.promote_records``), and whether those copies pass the flow's own registry rule
    (``hookup_flow.registry_result``) in that registry."""

    def __init__(self, control, register, manifests: Callable[[str], dict]):
        self.control, self.register, self.manifests = control, register, manifests  # manifests(kit digest)

    def copy(self, before: str, stage: str, kit_digest: str) -> dict:
        """Promote the kit's registry records from one stage to the next."""
        return use_case_kit.promote_records(self.control, self.register, self.manifests(kit_digest),
                                            source_stage=before, target_stage=stage, kit_digest=kit_digest)

    def publish(self, stage: str, kit_digest: str) -> dict:
        """Build re-submits the kit's records in ``stage``'s own registry at ``kit_digest`` (a rollback or roll
        forward: the records hold the last published kit's digest); a Control approver then approves them."""
        return use_case_kit.publish_kit_records(self.control, self.register.stage_registry(stage).registry_id,
                                                self.manifests(kit_digest))

    def gate(self, stage: str, records: dict, kit_digest: str):
        """Return the registry gate result for a stage's records."""
        from aigp_console_api.onboarding import hookup_flow as flow

        return flow.registry_result(dict.fromkeys(records, kit_digest), records,
                                    registry_id=self.register.stage_registry(stage).registry_id,
                                    get_record=self.control.get_record)


def stage_records(session, config: dict, register, request_path: Path, request: dict) -> StageRecords:
    """The real registry side of a prepared request: its kit's record manifests (the kit checkout and the kit template
    the request was generated from, ``<request dir>/kit/template.json``) and the register's stage registries."""
    kit_dir = ROOT / use_case_kit.use_case_record(config, request["use_case_ref"])["kit"]["dir"]
    template = json.loads((request_path.parent / "kit" / "template.json").read_text(encoding="utf-8"))
    gateway_url = register.require(f"stacks.{config['stacks']['gateway_foundation']}.outputs.GatewayUrl")

    def manifests(kit_digest: str) -> dict:
        manifest, _ = use_case_kit.load_manifest(kit_dir, config)
        return use_case_kit.kit_registry_manifests(manifest, template, kit_digest=kit_digest, gateway_url=gateway_url,
                                                   source_revision=use_case_kit.kit_commit(kit_dir.parent))
    return StageRecords(use_case_kit.registry_control(session, config), register, manifests)


def promotion_request(ctx, request: dict, stage: str, attempt: int, records: StageRecords, *, before: str,
                      kit_digest: str, sleep=time.sleep, staged_path: Path | None = None) -> dict:
    """The one owner of "prepare a later stage" (``aigp promote`` and ``check_promotion``): that stage's request with
    the approved records of ``before`` copied into ``stage``'s own registry, returned only once the flow's registry rule
    passes on the copies, so no hook-up attempt is spent on a record still waiting for a Control approver."""
    from agentic_harness_delivery.deployment.hookup_kit import REGISTRY_RECORD_IDS
    from aigp_console_api.onboarding import hookup_flow as flow

    staged = stage_request(ctx, request, stage, attempt)
    copied = records.copy(before, stage, kit_digest)
    staged["inputs"] = {**staged["inputs"], REGISTRY_RECORD_IDS: copied}
    if staged_path is not None:  # before the wait: the approver's --request must name the copies' ids, not the stage before's
        staged_path.write_text(json.dumps(staged, indent=2) + "\n", encoding="utf-8")
    # approve-records --stage S defaults to S's newest recorded attempt, an older kit's: name the staged request.
    request_arg = f" --request {staged_path}" if staged_path is not None else ""
    print(f"waiting for a Control approver: {stage} records {sorted(copied)} "
          f"(np_console.py approve-records --stage {stage} --kit-digest {kit_digest}{request_arg})", flush=True)
    deadline, poll = ctx.settings["deadlines_seconds"]["approval"], ctx.settings["poll_seconds"]
    for _ in range(max(1, deadline // poll)):
        result = records.gate(stage, copied, kit_digest)
        if result.status is flow.RuleStatus.MET:
            return staged
        sleep(poll)
    raise runner.Refused(f"the {stage} records were not APPROVED within {deadline} s: {result.reason}")


def await_hookup(ctx: Context, ref: str) -> tuple[str, dict]:
    """Poll GET /v1/execute/hookups/{ref} until its execution is terminal (or the Console refuses), within the hook-up
    deadline: ("present", the view), else ("absent", an UNKNOWN view naming the last answer)."""
    def finished():
        code, view, _ = ctx.console.call("operator", "GET", f"/v1/execute/hookups/{ref}")
        if code == 401:  # an expired token: the next poll signs in again (Tokens), never a terminal FAIL
            return None
        return view if code >= 400 or str(view.get("status")).upper() in TERMINAL else None
    found, view = wait_for(ctx, f"{ref} execution", finished, "hookup")
    return found, view if found == "present" else {"hookup_ref": ref, "status": "UNKNOWN", "reason": view}


def check_promotion(ctx: Context, records: StageRecords | None = None) -> dict:
    """Check promotion: the same kit digest goes through every later stage (prepare, then approve)."""
    hub_stages = ctx.live.hub()["ci_cd"]["cd_stages"]
    try:  # the register's latest SUCCEEDED first-stage attempt and its request; a missing row stops here
        first, path = ctx.live.latest_attempt(hub_stages[0], "SUCCEEDED")
    except runner.Refused as refused:
        return outcome("FAIL", f"nothing to promote from: {refused}", hub_stages=hub_stages)
    request = json.loads(path.read_text(encoding="utf-8"))
    stages, use_case = kit_stages(request), first.use_case_ref
    # Every hub CD stage after the first is a promotion (the hub owns the list; np.toml keeps no copy).
    later = [stage for stage in hub_stages[1:] if stage in stages]
    if later != hub_stages[1:] or stages[:1] != hub_stages[:1]:
        return outcome("BLOCKED", f"the kit lists stages {stages} (hub {hub_stages}); promotion needs "
                       f"{hub_stages} in the hub CD baseline and the kit", kit_stages=stages, hub_stages=hub_stages)
    live_state = sibling_tool("live_state")
    register = live_state.Register.for_environment(ctx.config["environment"], ctx.live.root)
    views = [first.model_dump(mode="json")]
    for stage in later:
        # A re-run of the same kit: that stage's SUCCEEDED run of this digest stands (a new one is a no-change set).
        try:
            done = register.latest_attempt(use_case, stage)
        except live_state.Missing:
            done = None
        if done is not None and done.kit_digest == first.kit_digest:
            views.append(done.model_dump(mode="json"))
            continue
        attempt = register.next_attempt_seq(use_case, stage)
        if records is None:
            records = stage_records(ctx.session, ctx.config, register, path, request)
        before = hub_stages[hub_stages.index(stage) - 1]
        try:
            staged = promotion_request(ctx, request, stage, attempt, records, before=before,
                                       kit_digest=first.kit_digest, sleep=ctx.clock.sleep,
                                       staged_path=path.parent / f"hookup-request-{stage}-{attempt}.json")
        except (runner.Refused, use_case_kit.StepRefused) as refused:
            return outcome("FAIL", f"prepare {stage}: {refused}", views=views)
        status, prepared, _ = ctx.console.call("preparer", "POST", "/v1/execute/hookups", staged)
        if status not in (200, 201):
            return outcome("FAIL", f"prepare {stage} answered {status}", views=views, refusal=prepared)
        ref = prepared["hookup_ref"]
        # The register owns the attempt numbers: record this one before its run, as aigp promote does.
        register.record("hookup_attempts", ref, live_state.HookupAttemptRecord, hookup_ref=ref, use_case_ref=use_case,
                        stage=stage, attempt_seq=attempt, kit_digest=first.kit_digest, status="requested",
                        request=str(path))
        status, approved, _ = ctx.console.call("operator", "POST", f"/v1/execute/hookups/{ref}/approve")
        if status != 200:
            return outcome("FAIL", f"approve {ref} answered {status}", views=views, refusal=approved)

        found, view = await_hookup(ctx, ref)
        views.append(view)
        if found != "present" or view.get("status") != "SUCCEEDED":
            return outcome("FAIL" if found == "present" else "UNKNOWN", f"{ref} ended {views[-1].get('status')}",
                           views=views)
    digests = {view["kit_digest"] for view in views}
    return outcome("PASS" if len(digests) == 1 else "FAIL",
                   f"{' -> '.join(view['stage'] for view in views)} with {len(digests)} kit digest(s)",
                   views=[{key: view.get(key) for key in ("hookup_ref", "stage", "kit_digest", "execution_arn",
                                                          "status", "prepared_by")} for view in views])


HOOKUP_VIEW_KEYS = ("hookup_ref", "stage", "kit_digest", "execution_arn", "status", "rollback_of")


KIT_SOURCE_REVISION = "kit-source-revision"  # use_case_kit.py hookup-request writes it beside the request


def kit_record_manifests(path: Path, kit_digest: str, gateway_url: str) -> dict:
    """The registry records of the kit of request ``path``, from that kit's own files (its signed ``kit/`` folder and
    the kit commit hookup-request wrote beside it), never the current checkout: a rollback's records describe the
    artifact that runs. Refused when the folder is not that kit's or lacks a file."""
    from agentic_harness_delivery.deployment.hookup_kit import HookupKit, KitManifest

    request = json.loads(path.read_text(encoding="utf-8"))
    envelope = json.loads(base64.b64decode(request["kit_envelope"]))
    kit = HookupKit.model_validate_json(base64.b64decode(envelope["payload"]))
    if kit.digest != kit_digest:
        raise runner.Refused(f"{path} is the request of kit {kit.digest}, not {kit_digest}")
    revision, pins = path.parent / KIT_SOURCE_REVISION, {item.name: item.digest for item in kit.artifacts}
    if not revision.is_file():
        raise runner.Refused(f"{revision} is missing: the kit commit of {kit_digest} is unknown, so its records "
                             "cannot be rebuilt; rerun use_case_kit.py hookup-request for that kit")
    files = {}
    for name in ("kit-manifest.json", "template.json"):
        file = path.parent / "kit" / name
        text = file.read_text(encoding="utf-8") if file.is_file() else None
        if text is None or "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest() != pins.get(name):
            raise runner.Refused(f"{file} is missing or is not the {name} kit {kit_digest} signed")
        files[name] = json.loads(text)
    return use_case_kit.kit_registry_manifests(
        KitManifest.model_validate(files["kit-manifest.json"]["manifest"]), files["template.json"],
        kit_digest=kit_digest, gateway_url=gateway_url, source_revision=revision.read_text(encoding="utf-8").strip())


def release_records(ctx: Context, register, stage: str, kit_digest: str, path: Path) -> dict:
    """The operator's step before a rollback or roll forward to ``kit_digest`` (the kit of request ``path``): Build
    re-submits that kit's own records (``kit_record_manifests``) in the stage registry, then the Controller approves
    them (np_console.py approve-records), so the flow's registry_approved rule passes like on any release."""
    from agentic_harness_delivery.deployment.hookup_kit import REGISTRY_RECORD_IDS

    request = json.loads(path.read_text(encoding="utf-8"))
    gateway_url = register.require(f"stacks.{ctx.config['stacks']['gateway_foundation']}.outputs.GatewayUrl")
    records = StageRecords(use_case_kit.registry_control(ctx.session, ctx.config), register,
                           lambda digest: kit_record_manifests(path, digest, gateway_url))
    published = records.publish(stage, kit_digest)
    return sibling_tool("np_console").approve_records(
        ctx.config, ctx.console, {**request, "inputs": {**request["inputs"], REGISTRY_RECORD_IDS: published}},
        stage=stage, kit_digest=kit_digest, reason=f"np acceptance rollback check to {kit_digest}")


def check_rollback(ctx: Context, records: Callable[..., dict] | None = None) -> dict:
    """EXE-9: roll the first hub CD stage back to its previous approved kit digest (POST
    /v1/execute/hookups/{ref}/rollback, a new flow run approved by the operator, never the kit's preparer), then always
    forward again the same way, so the stage ends on the digest it started on. Before each run the target kit's
    registry records are re-submitted and approved by the Controller (``release_records``), as an operator would.
    Each run is recorded in the register like any attempt; the forward one keeps the current attempt's request, so
    promotion still finds it."""
    stage = ctx.live.hub()["ci_cd"]["cd_stages"][0]
    try:
        current, _path = ctx.live.latest_attempt(stage, "SUCCEEDED")
    except runner.Refused as refused:
        return outcome("FAIL", f"nothing to roll back: {refused}", stage=stage)
    live_state = sibling_tool("live_state")
    register = live_state.Register.for_environment(ctx.config["environment"], ctx.live.root)
    records = records or (lambda *args: release_records(ctx, register, *args))
    # The Console restores the latest earlier digest of this stage; its request file names that kit's records.
    earlier = [item for item in register.load().hookup_attempts.values()
               if (item.use_case_ref, item.stage) == (current.use_case_ref, stage) and item.request
               and item.attempt_seq < current.attempt_seq and item.kit_digest not in (None, current.kit_digest)
               and Path(item.request).is_file()]
    if not earlier:
        return outcome("FAIL", f"no earlier {stage} attempt of another kit digest with a request file in the register",
                       stage=stage, from_attempt=current.hookup_ref)
    previous = max(earlier, key=lambda item: item.attempt_seq)
    runs: list[dict] = []

    def roll(source_ref: str, target, request: str | None) -> dict | None:
        try:  # the Controller approval of the target kit's records, before the run that needs them
            records(stage, target.kit_digest, Path(target.request))
        except Exception as error:  # np_console's runner.Refused is another module's class; any error stops the run
            runs.append({"rollback_of": source_ref, "status": "RECORDS_REFUSED", "kit_digest": target.kit_digest,
                         "refusal": f"{type(error).__name__}: {error}"})
            return None
        # The Console assigns the attempt (one above every attempt of the stage); the call's Idempotency-Key makes a
        # retry return the same run.
        status, view, _ = ctx.console.call("operator", "POST", f"/v1/execute/hookups/{source_ref}/rollback", {})
        if status != 201:  # the Console's refusal (409 no earlier approved digest, 503 no flow), unchanged
            runs.append({"rollback_of": source_ref, "status": status, "refusal": view})
            return None
        ref, seq = view["hookup_ref"], view["attempt_seq"]
        fields = dict(hookup_ref=ref, use_case_ref=current.use_case_ref, stage=stage, attempt_seq=seq,
                      kit_digest=view.get("kit_digest"), request=request)
        register.record("hookup_attempts", ref, live_state.HookupAttemptRecord, status="requested", **fields)
        _found, done = await_hookup(ctx, ref)
        register.record("hookup_attempts", ref, live_state.HookupAttemptRecord, **{
            **fields, "status": str(done.get("status")), "execution_arn": done.get("execution_arn"),
            "kit_digest": done.get("kit_digest") or fields["kit_digest"]})
        runs.append({key: done.get(key) for key in HOOKUP_VIEW_KEYS}
                    | ({"reason": done["reason"]} if "reason" in done else {}))
        return runs[-1]

    back = roll(current.hookup_ref, previous, previous.request)
    forward = roll(back["hookup_ref"], current, current.request) if back else None
    rolled_back = bool(back) and back["status"] == "SUCCEEDED" and back["kit_digest"] != current.kit_digest
    restored = bool(forward) and forward["status"] == "SUCCEEDED" and forward["kit_digest"] == current.kit_digest
    unknown = any(run.get("status") == "UNKNOWN" for run in runs)
    result = "PASS" if rolled_back and restored else "UNKNOWN" if unknown else "FAIL"
    return outcome(result, f"{stage} {current.kit_digest} -> "
                   + " -> ".join(f"{run.get('kit_digest') or run.get('refusal')} {run['status']}" for run in runs)
                   + ("" if restored else f"; {stage} is not back on {current.kit_digest}"),
                   stage=stage, from_attempt=current.hookup_ref, from_digest=current.kit_digest, runs=runs)


DRAINING = "The use case is draining"  # durable_routes / hookup_routes: the refusal of a new start


def check_flow_cancel_drain(ctx: Context) -> dict:
    """T9.15 on AIGP's own hook-up flow (a use case's own durable runs are its job). Starts and stops nothing: cancel
    targets the first CD stage's latest finished attempt, so the Console writes its receipt and leaves the settled run
    as it is; drain is an expiring DRAIN override on the use case (POST /v1/execute/resilience/overrides), then a
    rollback request at attempt_seq 1 (never a new attempt, so it can start nothing) must be refused as draining,
    then always the drain's restore on the same route, after which the same request is refused only for its
    attempt_seq (the rollback route checks the drain before the attempt_seq, so the two 409s tell the states apart
    without starting a run). The drain's routing scope is the application, as ``durable_routes.draining`` reads it
    (r2-a 2026-12-10: the client's scope matched nothing). Without the durable backend and the adopter's review
    adapter (np) cancel answers 503 and the check is UNKNOWN with that text, never PASS."""
    head, bundle, _catalog = use_case_kit.published_bundle(ctx.session, console_stack=ctx.config["stacks"]["console"],
                                                        scope_ref=ctx.live.hub()["scope_ref"])
    edition = bundle.edition.model_dump(mode="json") if getattr(bundle, "edition", None) else None
    reason = not_applicable(edition).get("flow-cancel-drain")
    if reason:  # before any cancel or drain; the milestone re-checks the recorded edition
        return outcome("NOT_APPLICABLE", reason, edition=edition, bundle_ref=head.bundle_ref, prod_gaps=[61, 62])
    stage = ctx.live.hub()["ci_cd"]["cd_stages"][0]
    try:
        current, _path = ctx.live.latest_attempt(stage, "SUCCEEDED")
    except runner.Refused as refused:
        return outcome("FAIL", f"no finished {stage} attempt to cancel: {refused}", stage=stage)
    ref, target, scope = current.hookup_ref, current.use_case_ref, ctx.live.client()["application_ref"]
    cancel_status, cancel, _ = ctx.console.call(
        "operator", "POST", f"/v1/execute/durable/runs/{ref}/cancel",
        {"reason": f"np acceptance {ctx.run}: no-op cancel of a finished run"})
    cancelled = cancel_status == 200 and cancel.get("state_after") == "succeeded"
    status, state, version = read_pause(ctx, scope, target)
    if status != 200:
        return outcome("FAIL", f"override read answered {status}", cancel=cancel, pause=state)
    drain = {"target_ref": target, "routing_scope": scope, "action": "drain", "reason_code": "np_acceptance",
             "expires_at": (ctx.clock.now() + timedelta(minutes=ctx.settings["pause_minutes"])).isoformat(),
             **({"expected_version": version} if version else {})}
    status, drained, _ = ctx.console.call("operator", "POST", "/v1/execute/resilience/overrides", drain)
    if status != 200:
        return outcome("FAIL", f"drain answered {status}", cancel=cancel, drained=drained)
    probe = f"/v1/execute/hookups/{ref}/rollback"
    try:
        during = ctx.console.call("operator", "POST", probe, {"attempt_seq": 1})[:2]
    finally:  # always lift the drain on the same route (it also expires on its own at expires_at)
        restore_status, restored, _ = ctx.console.call("operator", "POST", "/v1/execute/resilience/overrides", {
            **drain, "action": "restore", "expected_version": drained.get("version")})
    after = ctx.console.call("operator", "POST", probe, {"attempt_seq": 1})[:2]
    refused_draining = during[0] == 409 and DRAINING in str(during[1])
    lifted = restore_status == 200 and after[0] == 409 and DRAINING not in str(after[1])
    unconfigured = cancel_status == 503  # no other route stops a hook-up execution
    result = ("FAIL" if not (refused_draining and lifted) else "PASS" if cancelled
              else "UNKNOWN" if unconfigured else "FAIL")
    told = cancel.get("detail") if unconfigured and isinstance(cancel, dict) else (
        cancel.get("state_after") if isinstance(cancel, dict) else "")
    return outcome(result, f"cancel {ref} -> {cancel_status} {told}; "
                   f"start while draining -> {during[0]}{' draining' if refused_draining else ''}; restore "
                   f"{restore_status}; start after -> {after[0]}{' still draining' if DRAINING in str(after[1]) else ''}",
                   hookup_ref=ref, cancel=cancel, drained=drained, during=list(during), restored=restored,
                   after=list(after), prod_gaps=[61, 62])


def check_registry_gate(ctx: Context) -> dict:
    """Only APPROVED Agent Registry records reach Execution: the hook-up preflight's registry rule, run read-only on the
    wave's request and its stage registry's live record, passes it as read and refuses it unapproved or of another
    digest. GetRegistryRecord and ListTagsForResource only; the check never approves or changes a record."""
    from agentic_harness.control_plane.registry.providers.aws.control import stage_registries
    from agentic_harness_delivery.deployment.hookup_kit import REGISTRY_RECORD_IDS, HookupKit
    from aigp_console_api.onboarding import hookup_flow as flow

    request = json.loads(ctx.live.hookup_request().read_text(encoding="utf-8"))
    envelope = json.loads(base64.b64decode(request["kit_envelope"]))
    kit = HookupKit.model_validate_json(base64.b64decode(envelope["payload"]))
    records = request["inputs"].get(REGISTRY_RECORD_IDS) or {}
    # shortcut: the artifacts are the request's own record names (the signed template stays in KitBucket); the
    # hook-up Lambda checks the full set (hookup_flow.registry_deployed). Read the template here if this check gates.
    stage, deployed = kit.stages[0], dict.fromkeys(records, kit.digest)
    cfn = ctx.aws("cloudformation")
    stack = cfn.describe_stacks(StackName=ctx.config["stack_steps"]["np-hookup"]["stack"])["Stacks"][0]
    arns = next((item["ParameterValue"] for item in stack.get("Parameters") or ()
                 if item["ParameterKey"] == "StageRegistryArns"), "")
    control = ctx.aws("agent-registry-control")
    registry_id = stage_registries(
        arns, lambda arn: control.list_tags_for_resource(resourceArn=arn).get("tags") or {}).get(stage)
    live: dict = {}

    def read(registry, record_id):
        live.update(control.get_registry_record(registryId=registry, recordId=record_id))
        return live

    as_read = flow.registry_result(deployed, records, registry_id=registry_id, get_record=read)
    if as_read.status is not flow.RuleStatus.MET:
        return outcome("FAIL", f"the approved record does not pass: {as_read.reason}", stage=stage, records=records)
    variants = {"unapproved": {**live, "status": "PENDING_APPROVAL"},
                "other-digest": {**live, "customMetadata": {**(live.get("customMetadata") or {}),
                                                            "artifact_digest": "sha256:" + "0" * 64}}}
    refused = {name: flow.registry_result(deployed, records, registry_id=registry_id,
                                          get_record=lambda *_ids, record=record: record).reason
               for name, record in variants.items()}
    passed = all(refused.values())
    return outcome("PASS" if passed else "FAIL",
                   "approved record passes; unapproved and other-digest records are refused" if passed
                   else f"a variant was not refused: {refused}", stage=stage, registry=registry_id,
                   record_id=live.get("recordId"), record_status=live.get("status"), refused=refused)


HELPER_AGENTS = ROOT / "apps/console/api/src/aigp_console_api/aigp_agents/agents"  # one <agent>.toml per helper agent
HELPER_PROMPT = "In one sentence, what should a Builder check before submitting this release candidate?"


def helper_routes(ctx: Context) -> dict[str, tuple[str, str, dict]]:
    """T7.10: each helper agent's Console route as (test user, path, small fixed body). Each is called as the test
    user whose role grants the read action of a persona the agent's config serves (roles.json). The Controller's
    rows ask in the hub scope: console-admin is granted the hub, not the use case's application (np.toml)."""
    app = ctx.live.client()["application_ref"]
    # The newest certified candidate the Builder can see in any application: np builds them for application:reference,
    # not the use case's application (live r3-a 2026-12-10), and a review needs a certified one.
    status, candidates, _ = ctx.console.call("builder", "GET", "/v1/build/candidates")
    certified = sorted((item for item in candidates if item.get("state") == "certified"),
                       key=lambda item: item["created_at"]) if status == 200 and isinstance(candidates, list) else []
    candidate = certified[-1]["candidate_ref"] if certified else None
    hub, hub_stages = ctx.live.hub()["scope_ref"], ctx.live.hub()["ci_cd"]["cd_stages"]
    review = {"candidate_ref": candidate, "hub_scope_ref": hub, "persona": "build"}
    return {
        "assistant": ("builder", "/v1/assistant/proposals",
                      {"section": "build", "application_ref": app, "message": HELPER_PROMPT}),
        "build_review": ("builder", "/v1/build/reviews", {**review, "agent": "build_review"}),
        "iam_review": ("builder", "/v1/build/reviews", {**review, "agent": "iam_review"}),
        "registry_search": ("builder", "/v1/registry/search",
                            # a stage registry is searched by its CD stage: r4-a (2026-12-11) named none and the model
                            # passed the scope ref as the stage (503, no registry tagged aigp:stage=application:probe)
                            {"persona": "build", "scope_ref": app, "question": "Which approved agents can I reuse "
                             f"in the {hub_stages[0]} stage?"}),
        "contradiction_check": ("controller", "/v1/control/drafts/contradiction-check",
                                {"persona": "control", "scope_ref": hub, "question": "Does the spoke draft conflict with the hub?"}),
        "policy_drafting": ("controller", "/v1/control/policy-drafting",
                            {"persona": "control", "scope_ref": hub, "question": "Draft a control that tightens tool use."}),
        "evidence_review": ("controller", "/v1/control/releases/evidence-review",
                            {"persona": "control", "scope_ref": hub, "question": "Which evidence items are gaps?"}),
        "deployment_planning": ("operator", "/v1/control/releases/deployment-plan",
                                {"persona": "execute", "scope_ref": app, "question": "Plan the next deployment."}),
        # np has no observer test user; console-operator holds fleet:read, the health persona's read action.
        "observability_triage": ("operator", "/v1/observer/triage",
                                 {"persona": "health", "scope_ref": app, "question": "What is the likely cause of open findings?"}),
    }


def check_helper_agents(ctx: Context) -> dict:
    """One live call per AIGP helper agent through its Console route; a row per agent (an agent proposes and never
    gates: only the HTTP status decides, never the answer's content). One failing agent fails the check, after
    every other agent has been called and recorded; an agent without a route makes the check UNKNOWN."""
    routes, rows = helper_routes(ctx), []
    for agent in sorted(path.stem for path in HELPER_AGENTS.glob("*.toml")):
        if agent not in routes:
            rows.append({"agent": agent, "route": None, "status": "no_route", "gaps": [38, 43]})
            continue
        who, path, body = routes[agent]
        if body.get("candidate_ref", "") is None:  # a review needs a release candidate; this check never builds one
            rows.append({"agent": agent, "route": f"POST {path}", "persona": who, "status": "no_candidate",
                         "needs": "a release candidate of the use case's application (Build: system, bind-control, "
                                  "CI run)", "gaps": [38, 43]})
            continue
        started = time.monotonic()
        try:
            status, payload, headers = ctx.console.call(who, "POST", path, body)
        except Exception as error:  # noqa: BLE001 - recorded, so the other agents are still called
            status, payload, headers = None, {"error": f"{type(error).__name__}: {error}"}, {}
        proposal = (payload.get("proposal") or payload) if isinstance(payload, dict) else {}
        rows.append({"agent": agent, "route": f"POST {path}", "persona": who, "status": status,
                     "latency_ms": round((time.monotonic() - started) * 1000),
                     "output_digest": "sha256:" + hashlib.sha256(
                         json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16],
                     "model_ref": proposal.get("model_ref"), "summary_head": str(proposal.get("summary", ""))[:200],
                     "request_id": headers.get("x-amzn-requestid") or headers.get("apigw-requestid"),
                     "error_body": None if status == 200 else json.dumps(payload, default=str)[:1500],
                     "gaps": [38, 43]})
    failed = [row["agent"] for row in rows if row["status"] not in (200, "no_route", "no_candidate")]
    unrouted = [row["agent"] for row in rows if row["status"] == "no_route"]
    uncalled = [row["agent"] for row in rows if row["status"] == "no_candidate"]
    result = "FAIL" if failed else "UNKNOWN" if unrouted or uncalled else "PASS"
    return outcome(result, f"{len(rows) - len(failed) - len(unrouted) - len(uncalled)} of {len(rows)} helper agents "
                   "answered 200" + (f"; failed: {failed}" if failed else "")
                   + (f"; no Console route: {unrouted}" if unrouted else "")
                   + (f"; no release candidate to review: {uncalled}" if uncalled else ""),
                   agents=rows)


SPOKE_REFUSED = "spoke_bundle_refused"  # spokes.SpokeService.publish: the contradiction gate's 422 code


def check_spoke_bundle(ctx: Context) -> dict:
    """T7.3: one signed spoke bundle for the probe use case that inherits the hub (its rules unchanged, its catalog
    picking every hub entry), read back KMS-verified into the register's bundle_heads; then a spoke rule that lowers the
    hub's retention is refused with ``spoke_bundle_refused`` and the spoke head does not move. Idempotent: the spoke
    record is reused, and a spoke head already resolved on the current hub is not republished."""
    hub_scope = ctx.live.hub()["scope_ref"]

    def published(scope, live=None):
        return use_case_kit.published_bundle(ctx.session, console_stack=ctx.config["stacks"]["console"],
                                             scope_ref=scope, live=live)

    hub_head, hub, hub_catalog = published(hub_scope)
    items = json.loads(hub_catalog)
    spoke_id = ctx.live.client()["allocation"]["use_case"].rsplit(":", 1)[-1]
    scope, calls = f"spoke:{spoke_id}", []  # Console calls only: this check makes no Gateway call

    def call(method, path, body=None):
        status, payload, _headers = ctx.console.call("controller", method, path, body)
        calls.append({"method": method, "path": path, "status": status,
                          "code": refusal_code(payload) if status >= 400 else None})
        return status, payload

    def failed(step, status, payload):
        return outcome("FAIL", f"{step} answered {status}", step=step, status=status,
                       body=json.dumps(payload, default=str)[:1500], console_calls=calls)

    status, record = call("POST", "/v1/spokes", {"spoke_id": spoke_id, "display_name": f"{spoke_id} spoke",
                                                 "hub_scope_ref": hub_scope, "owner_ref": "persona:controller"})
    if status != 201:  # the route answers 201 with the existing record on a rerun of the same saga
        return failed("POST /v1/spokes", status, record)
    # Inherit the hub: its published rules (budgets stay the hub's: a spoke may not restate the account budget), every
    # hub model, tool and MCP server picked, and no CI and CD baseline of its own (the hub's applies).
    rules = {**hub.model_dump(mode="json"), "budgets": []}
    catalog = {"bundle_ref": hub.ref, "bundle_digest": hub.digest, "level": "spoke",  # the publisher re-binds both
               "picks": [*(m["model_id"] for m in items.get("models", ())),
                         *(t["tool_id"] for t in items.get("tools", ())),
                         *(s["server_id"] for s in items.get("mcp_servers", ()))]}
    status, activation = call("GET", f"/v1/control/activation?scope_ref={quote(scope)}")
    if status != 200:
        return failed("GET /v1/control/activation", status, activation)
    if not activation:  # first run: activate the spoke profile with its bundle (the activation is the publish)
        status, hub_activation = call("GET", f"/v1/control/activation?scope_ref={quote(hub_scope)}")
        if status != 200 or not hub_activation:
            return failed("GET /v1/control/activation (hub)", status, hub_activation)
        status, draft = call("POST", "/v1/control/drafts", {
            "profile_id": f"control:spoke-{spoke_id}", "version": 1, "scope_ref": scope,
            "parent_profile_refs": [hub_activation["profile_ref"]], "mode": hub.mode.value})
        if status != 201:
            return failed("POST /v1/control/drafts", status, draft)
        status, answer = call("POST", f"/v1/control/drafts/{draft['draft_ref']}/catalog", {
            "expected_digest": draft["effective_digest"], "catalog": catalog, "rules": rules})
        if status != 200:
            return failed("POST /v1/control/drafts/{draft_ref}/catalog", status, answer)
        how = "activated with its bundle"
    elif published(scope)[1].hub_ref == hub_head.bundle_ref:
        how = "reused: already resolved on the current hub"
    else:
        status, answer = call("POST", f"/v1/spokes/{spoke_id}/bundle",
                              {"expected_hub_ref": hub_head.bundle_ref, "catalog": catalog, "rules": rules})
        if status != 200:
            return failed("POST /v1/spokes/{id}/bundle", status, answer)
        how = "republished on the current hub"
    register = sibling_tool("live_state").Register.for_environment(ctx.config["environment"], ctx.live.root)
    head, bundle, _catalog = published(scope, register)  # KMS-verified, then recorded in bundle_heads
    recorded = register.load().bundle_heads.get(scope)
    if bundle.hub_ref != hub_head.bundle_ref or recorded is None or recorded.bundle_ref != head.bundle_ref:
        return outcome("FAIL", f"the spoke head {head.bundle_ref} names hub {bundle.hub_ref} (current "
                       f"{hub_head.bundle_ref}) or bundle_heads does not hold it ({recorded})", spoke_scope=scope)

    days = hub.keys_storage.retention_days
    if not days or days < 2:
        return outcome("FAIL", f"the hub sets retention {days}: no lower value to try", spoke_scope=scope)
    weaker = {**rules, "keys_storage": {**rules["keys_storage"], "retention_days": days - 1}}
    status, refusal = call("POST", f"/v1/spokes/{spoke_id}/bundle",
                           {"expected_hub_ref": hub_head.bundle_ref, "catalog": catalog, "rules": weaker})
    detail = refusal.get("detail") if isinstance(refusal, dict) else None
    paths = [item.get("path") for item in detail.get("findings", ())] if isinstance(detail, dict) else []
    _status, after = call("GET", f"/v1/control/bundles/head?scope_ref={quote(scope)}")
    code = refusal_code(refusal)
    refused = (status == 422 and code == SPOKE_REFUSED and "bundle.keys_storage.retention_days" in paths
               and after.get("bundle_ref") == head.bundle_ref)
    return outcome(
        "PASS" if refused else "FAIL",
        f"spoke {head.bundle_ref} on {hub_head.bundle_ref} ({how}) is in bundle_heads; a lower retention "
        + ("is refused with spoke_bundle_refused" if refused
           else f"was not refused as expected ({status} {code}, head after {after.get('bundle_ref')})"),
        spoke_scope=scope, publish=how, hub_ref=hub_head.bundle_ref, spoke_ref=head.bundle_ref,
        spoke_digest=head.bundle_digest, bundle_heads=recorded.model_dump(mode="json"),
        weakening={"retention_days": [days, days - 1], "status": status, "code": code, "paths": paths},
        head_after=after.get("bundle_ref"), console_calls=calls)


class Check(NamedTuple):
    """A check's runner, the Demo and Both gaps of plan section 20 it gives a receipt for (Prod gaps 33, 47 and 57
    are checked here too but close in the P waves), and whether it is read-only: no POST, PUT or DELETE to the
    Console and no AWS write in its own code (Try the agent is a POST, so a check that calls it is not), so
    ``run_round`` may run it beside the other read-only checks."""
    run: Callable[[Context], dict]
    gaps: tuple[int, ...]
    read_only: bool = False


CHECKS: dict[str, Check] = {
    "try-agent": Check(check_try_agent, (10, 11, 12, 25, 27)),  # 27: run_check gates every check on the approved release
    "fallback": Check(check_fallback, (32,)),
    "budget": Check(check_budget, (46,)),
    "target-disabled": Check(check_target_disabled, (1, 16, 59)),
    "route-disable": Check(check_route_disable, (1,)),
    "credential-revoke": Check(check_credential_revoke, (1,)),
    "guardrail": Check(check_guardrail, ()),
    "direct-bedrock": Check(check_direct_bedrock, (39,), read_only=True),
    "policy-session": Check(check_policy_session, (15,)),
    "e2e-trace": Check(check_e2e_trace, ()),
    # memory: the KMS-verified published hub bundle's rule, read back at Execution
    "memory": Check(check_memory, (2,), read_only=True),
    "kms": Check(check_kms, (), read_only=True),
    "promotion": Check(check_promotion, (8, 53, 54, 55, 56)),  # 53, 56: the signed kit staged through the hook-up flow
    "registry-gate": Check(check_registry_gate, (31,), read_only=True),
    "helper-agents": Check(check_helper_agents, (38, 43)),  # T7.10: one live call per AIGP helper agent
    "rollback": Check(check_rollback, ()),
    # T9.15, AIGP's own hook-up flow only: gaps 61 and 62 are Prod gaps (parked for prod), so the receipt names them
    # in its evidence (prod_gaps), never in this Demo and Both tuple the milestone counts.
    "flow-cancel-drain": Check(check_flow_cancel_drain, ()),
    "spoke-bundle": Check(check_spoke_bundle, (13, 40)),  # T7.3: a signed spoke bundle and the weakening refusal
}

# T2.5: the checks each change type affects; a round runs those and reports every other check NOT_APPLICABLE with
# the change type as its cause, never FAIL. Only a promotion (to test or prod) runs every check, so the X-8 milestone's
# green runs (which need the full set) come only from promotion rounds.
CHANGE_CHECKS: dict[str, tuple[str, ...]] = {
    "pause": ("target-disabled", "route-disable", "credential-revoke"),
    "rollback": ("rollback",),
    "registry": ("registry-gate",),
    "console": ("try-agent",),
    "promotion": tuple(CHECKS),
}


def round_plan(change: str) -> dict[str, dict | None]:
    """Every check in order: ``None`` to run it, else its NOT_APPLICABLE outcome naming the change type."""
    return {name: None if name in CHANGE_CHECKS[change]
            else outcome("NOT_APPLICABLE", f"a {change} change does not affect {name} (CHANGE_CHECKS)", change=change)
            for name in CHECKS}


def expired(override: dict, now: datetime) -> bool:
    """An override past its ``expires_at`` holds nothing; an unreadable expiry is not expired (fail closed)."""
    try:
        return datetime.fromisoformat(override["expires_at"]) <= now
    except (KeyError, TypeError, ValueError):
        return False


def read_baseline(ctx: Context, *, after: bool = False) -> dict:
    """DR33: the clean baseline a check starts from and its cleanup must return to; ``dirty`` lists what differs.

    Clean: no pause, override or budget cap is live on the client's scope (GET /v1/execute/pause), the published hub
    head holds the hub file's budgets (the budget check no longer publishes the hub: its cap is an override), every client of the deployed Gateway head is verified, and Try the
    agent's last call is not a refusal. Before a check the last call is that check's own last one in this run (one
    fresh call if none, never another check's);
    after it a fresh call. A refused last or fresh call is read back as a restore is (``restore_read_back``): the
    baseline is dirty only when no call answers within that bound.
    """
    dirty = []
    last = ctx.last_calls.get(ctx.check)
    if after or last is None:  # first: a restore's read-back waits out a forbid still settling (np r5-d 11 Dec)
        if not (after and last and last["code"]):
            last = try_call(ctx, ctx.settings["try_prompt"])
        if last["code"] or last["refused"] or last["status"] != 200:
            # np r5-e 11 Dec: the baseline's one fresh call came back refused (the agent's tool call got 403
            # insufficient_scope at the Gateway's inbound auth) and the next call answered 10 s later. Read a refused
            # call back as a restore is (bounded, only an answer counts); a refusal that holds stays dirty.
            last = restore_read_back(ctx, last["code"])["call"] or last
    status, state, _ = read_pause(ctx, ctx.live.client()["scope_ref"])
    blocking = state.get("blocking_target_refs") if status == 200 else None
    capped = state.get("capped_target_refs") if status == 200 else None
    active = [item.get("target_ref") for item in state.get("overrides", ())
              if item.get("action") != "restore" and not expired(item, ctx.clock.now())] if status == 200 else None
    if status != 200 or blocking or capped or active:
        dirty.append(f"pause read answered {status}" if status != 200
                     else f"paused targets {blocking or []}, budget caps {capped or []}, active overrides {active}")
    hub = ctx.live.hub()
    _head, published, _catalog = use_case_kit.published_bundle(
        ctx.session, console_stack=ctx.config["stacks"]["console"], scope_ref=hub["scope_ref"])
    budgets = {"published": sorted(rule.model_dump_json() for rule in published.budgets),
               "hub_file": sorted(BudgetRule.model_validate(rule).model_dump_json() for rule in hub.get("budgets", ()))}
    if budgets["published"] != budgets["hub_file"]:
        dirty.append(f"the published hub head's budgets {budgets['published']} differ from the hub file's")
    head = ctx.live.gateway_head()
    # shortcut: every client of the head, not only the Console client (its ID is in SSM); np holds the np clients only.
    bindings = None if head is None else {client: item.get("binding")
                                          for client, item in (head.get("clients") or {}).items()}
    if not bindings or any(binding != "verified" for binding in bindings.values()):
        dirty.append("the Gateway head is not deployed COMPLETE" if bindings is None
                     else f"Gateway head clients not verified {bindings or 'none'}")
    call = {key: last.get(key) for key in ("status", "code", "refused", "request_id")} if isinstance(last, dict) else None
    if call is None or call["status"] != 200 or call["refused"]:
        dirty.append(f"Try the agent's last call is a refusal {call or last}")
    return {"pause": {"status": status, "blocking_target_refs": blocking, "capped_target_refs": capped,
                      "overrides": state.get("overrides") if status == 200 else state},
            "budgets": budgets, "gateway_bindings": bindings, "last_call": call, "dirty": dirty}


def run_check(ctx: Context, name: str) -> dict:
    """Run one check between two baseline reads (a dirty baseline is UNKNOWN or FAIL) and write its receipt."""
    check, gaps, _read_only = CHECKS[name]
    ctx.calls, ctx.check = [], name
    started = ctx.clock.now()
    baseline = None
    try:
        release = ctx.live.pre_release()
    except ReleaseUnknown as unknown:  # never run a check against a release nobody approved
        release, body = None, outcome("UNKNOWN", f"not run: {unknown}")
    else:
        baseline = {"before": ctx.baseline(ctx, False)}
        if baseline["before"]["dirty"]:  # DR33: never run a check on what an earlier check left behind
            body = outcome("UNKNOWN", f"dirty baseline: {'; '.join(baseline['before']['dirty'])}")
        else:
            from botocore.exceptions import ClientError
            try:
                body = check(ctx)
            except ClientError as error:  # an AWS refusal leaves the check unproven; the later checks still run
                aws = error.response.get("Error", {})
                body = outcome("UNKNOWN", f"AWS {error.operation_name} {aws.get('Code')}: {aws.get('Message')}",
                               aws_error={"operation": error.operation_name, "code": aws.get("Code"),
                                          "message": aws.get("Message")})
            baseline["after"] = ctx.baseline(ctx, True)
            if baseline["after"]["dirty"]:
                body = outcome("FAIL", f"{body['summary']}; cleanup did not return to the baseline: "
                               f"{'; '.join(baseline['after']['dirty'])}", **body["evidence"])
    receipt = {"check": name, "run": ctx.run, "result": body["result"], "summary": body["summary"],
               "at": started.isoformat(), "end_utc": ctx.clock.now().isoformat(),
               "principal": ctx.identity["Arn"], "pre_release": release, "baseline": baseline, "gaps": list(gaps),
               "gateway_calls": ctx.calls, "evidence": body["evidence"],
               "next_command": " ".join(["uv", "run", "--no-sync", "--with", "playwright", "python",
                                         "apps/console/infra/tools/np_acceptance.py", name, "--run", ctx.run])}
    return runner.write_receipt(ctx.run_dir / f"{name}.json", receipt)


def run_round(ctx: Context, plan: dict[str, dict | None], run: Callable[[Context, str], dict] = run_check,
              out: Callable[[str], None] = print) -> int:
    """Run a round's plan (``round_plan``): the checks that change state one at a time in CHECKS order, then the
    ``read_only`` ones side by side, at most np.toml np_acceptance.parallel_reads at once, each on its own Context
    copy. Never beside a check that changes state: every check's DR33 baseline calls Try the agent, which a pause
    refuses. Each line prints in CHECKS order once every earlier check has one. 0 when every check run passed, 1 when
    any did not, 2 (STOP) when one was refused."""
    names, lines, failed, shown = list(plan), {}, set(), [0]

    def flush() -> None:  # every line whose earlier lines are all out
        while shown[0] < len(names) and names[shown[0]] in lines:
            out(lines[names[shown[0]]])
            shown[0] += 1

    def done(name: str, receipt: dict) -> None:
        lines[name] = f"{receipt['result']} {name}: {receipt['summary']}"
        if receipt["result"] != "PASS":
            failed.add(name)
        flush()

    def stop(name: str, refused: Exception) -> int:
        print(f"STOP {name}: {refused}", file=sys.stderr)
        return 2

    for name, skipped in plan.items():
        if skipped:
            lines[name] = f"NOT_APPLICABLE {name}: {skipped['summary']}"
    for name in [name for name, skipped in plan.items() if not skipped and not CHECKS[name].read_only]:
        try:
            done(name, run(ctx, name))
        except runner.Refused as refused:
            return stop(name, refused)
    reads = [name for name, skipped in plan.items() if not skipped and CHECKS[name].read_only]
    with ThreadPoolExecutor(max_workers=ctx.settings["parallel_reads"]) as pool:
        futures = {pool.submit(run, replace(ctx, calls=[]), name): name for name in reads}
        for future in as_completed(futures):
            try:
                done(futures[future], future.result())
            except runner.Refused as refused:
                return stop(futures[future], refused)
    flush()  # a round with no check to run prints only its NOT_APPLICABLE lines
    return 1 if failed else 0


# --- Post-deploy smoke (host.py up, roll-artifact, stack-step; host.py smoke) -------------------------------

# A refusal token in the answer -> the hop that likely broke (first match wins; reasons before their codes).
SMOKE_HOPS = (
    ("control_state_stale", "control-delivery hops 5-gateway-head and 6-interceptors: the Gateway head is not "
                            "deployed, or an interceptor's AppConfig poll is past the staleness bound"),
    ("client_version_mismatch", "control-delivery hop 9-versions: the Gateway head holds versions of another "
                                "approved configuration than the interceptors'"),
    ("client_version_retired", "control-delivery hop 9-versions: the head no longer holds the admitted version"),
    ("BINDING_QUARANTINED", "control-delivery hop 8-binding: no VERIFIED hook-up binding names the client"),
    ("ADMISSION_DENIED", "interceptor IAM or KMS: agentcore-wiring hop runtime-outbound and the deploy preflight's "
                         "runtime_roles (a table, queue or bucket key not granted)"),
    ("TARGET_DISABLED", "control-delivery hop 7-overrides: an Executor pause or route disable is active"),
    (POLICY_DENIED, "policy engine: a Cedar forbid (an Executor pause, revoke or route disable) or no permit"),
)


def smoke_verdict(call: dict) -> str:
    """One line: PASS, or the status, refusal code and the hop that likely broke."""
    if call["status"] == 200 and call["answer_chars"]:
        return f"SMOKE PASS try-agent 200, {call['answer_chars']} characters (request {call['request_id']})"
    body = call.get("error_body") or ""
    # The policy engine refused a tool call with no policy session: the agent dropped the conversation ID (S).
    if "-32006" in body or "GatewayTargetError" in body or (call["status"] == 400 and "policy" in body.lower()):
        return (f"SMOKE REPORT try-agent {call['status']} policy_session_missing (request {call['request_id']}): "
                "the agent must pass the conversation ID on its own Gateway calls")
    hop = next(((token, where) for token, where in SMOKE_HOPS if token in body), None)
    reason = f"{call['code'] or 'no refusal code'}" + (f" {hop[0]}" if hop and hop[0] != call["code"] else "")
    return (f"SMOKE REPORT try-agent {call['status']} {reason} (request {call['request_id']}): likely "
            + (hop[1] if hop else "no known hop; read the body: " + body[:300]))


def warm_path(ctx: Context) -> Path:
    """The receipt of the last passing smoke call, next to the live receipts (np.toml receipts_dir)."""
    return ctx.live.root / ctx.config["live_runner"]["receipts_dir"] / "smoke" / "last-pass.json"


def warm_pass(ctx: Context) -> dict | None:
    """The last passing smoke call, when its receipt is intact and at most np.toml smoke_warm_minutes old (with its
    age); absent, edited, expired, future-dated or the window 0: None (the path may be cold)."""
    window = timedelta(minutes=ctx.config["live_runner"].get("smoke_warm_minutes", 0))
    try:
        body = json.loads(warm_path(ctx).read_text(encoding="utf-8"))
        stored = body.pop("receipt_digest")
        age = ctx.clock.now() - datetime.fromisoformat(body["at"])
        if stored != runner.digest(body) or not timedelta(0) <= age <= window or window <= timedelta(0):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return {**body, "age_seconds": round(age.total_seconds())}


def smoke_call(ctx: Context, prompt: str) -> dict:
    """One smoke call; a pass is recorded (warm_path) so a smoke soon after it knows the path is warm."""
    with runner.timed("smoke-call"):
        call = try_call(ctx, prompt)
    if smoke_verdict(call).startswith("SMOKE PASS"):
        runner.write_receipt(warm_path(ctx), {"at": ctx.clock.now().isoformat(), "request_id": call["request_id"]})
    return call


def smoke_attempts(ctx: Context, prompt: str, wait_seconds: int = 30) -> str:
    """The smoke verdict, after a warm-up call (T1.1): a first answer that passes is the verdict; any other (a cold
    path right after a deploy: a Gateway 403 insufficient_scope, a CloudFront 504) is followed by one more call after
    ``wait_seconds``, which gives the verdict, and both are reported. A smoke that passed within smoke_warm_minutes
    means the path is warm: a failed first call is the verdict at once, except a 504, which still waits and retries."""
    first = smoke_call(ctx, prompt)
    if smoke_verdict(first).startswith("SMOKE PASS"):
        return smoke_verdict(first)
    warm = warm_pass(ctx)
    if warm and first["status"] != 504:
        return (f"{smoke_verdict(first)} [no warm-up call: a smoke passed {warm['age_seconds']} s earlier "
                f"(request {warm['request_id']}), so the path was warm]")
    with runner.timed("smoke-warm-up"):
        ctx.clock.sleep(wait_seconds)
    return f"{smoke_verdict(smoke_call(ctx, prompt))} [after a warm-up call {wait_seconds} s earlier: {smoke_verdict(first)}]"


# T9.7: every GET route in the API contract, once, as a test user whose roles.json role may call it.
OPENAPI = ROOT / "apps/console/api/openapi.json"
ROLES = ROOT / "apps/console/infra/config/roles.json"
AWS_DENIED = re.compile(r"AccessDenied|UnauthorizedOperation|not authorized to perform")
AWS_ACTION = re.compile(r"not authorized to perform:? ([\w-]+:[\w-]+)")


def read_routes(contract: dict) -> list[tuple[str, list[str]]]:
    """The contract's GET routes (fewest path parameters first, so a list route answers before its items), each with
    its required query parameters."""
    routes = [(path, [item["name"] for item in operation.get("parameters", [])
                      if item.get("required") and item["in"] == "query"])
              for path, methods in contract["paths"].items() for verb, operation in methods.items() if verb == "get"]
    return sorted(routes, key=lambda route: route[0].count("{"))


def fill_path(route: str, answers: dict) -> tuple[str | None, str]:
    """The route with each path parameter taken from its list route's answer (the path before it); never invented."""
    path = ""
    for part in re.split(r"(\{\w+\})", route):
        if not part.startswith("{"):
            path += part
            continue
        name, listed = part[1:-1], path.rstrip("/")
        values = [value for value in find_values(answers.get(listed), f"^{name}$") if isinstance(value, str) and value]
        if not values:
            return None, (f"{part}: no {name} in the answer of GET {listed}" if listed in answers
                          else f"{part}: no list route answered at GET {listed}")
        path += quote(values[0], safe="")
    return path, ""


def role_of(actions: set[str], role_actions: dict) -> str:
    """The roles.json roles the user's session actions hold (the widest ones)."""
    held = [name for name, granted in role_actions.items() if set(granted) <= actions]
    return "+".join(name for name in held if not any(set(role_actions[name]) < set(role_actions[other])
                                                     for other in held)) or "no roles.json role"


def read_route_smoke(ctx: Context, contract: dict | None = None) -> dict:
    """T9.7: call each read route once as an allowed test user. 2xx or a typed AIGP refusal passes; an AWS AccessDenied
    fails, naming the route, the role and the AWS action with AWS's message unchanged. Write routes are never called."""
    contract = contract or json.loads(OPENAPI.read_text(encoding="utf-8"))
    role_actions = json.loads(ROLES.read_text(encoding="utf-8"))["role_actions"]
    users, unavailable = {}, {}
    for who in ctx.settings["users"]:
        try:
            status, session, _ = ctx.console.call(who, "GET", "/v1/session")
        except runner.Refused as refused:
            unavailable[who] = str(refused)
            continue
        if status == 200:
            users[who] = set(session.get("actions", []))
        else:
            unavailable[who] = f"GET /v1/session answered {status}"
    if not users:
        raise runner.Refused(f"no test user signed in: {unavailable}")
    answers, passed, skipped, failed = {}, [], [], []
    for route, needs in read_routes(contract):
        path, why = fill_path(route, answers)
        if needs or path is None:
            skipped.append({"route": route, "reason": why or f"required query {', '.join(needs)}: no value is invented"})
            continue
        who = next(iter(users))
        try:
            status, payload, _ = ctx.console.call(who, "GET", path)
            detail = payload.get("detail") if isinstance(payload, dict) else None
            if status == 403 and isinstance(detail, dict) and detail.get("code") == "action_denied":
                action = str(detail.get("message", "")).removesuffix(" is not permitted")
                holder = next((name for name, held in users.items() if action in held), None)
                if holder is None:
                    skipped.append({"route": route, "reason": f"no test user's role holds {action}"})
                    continue
                who = holder
                status, payload, _ = ctx.console.call(who, "GET", path)
        except Exception as error:  # noqa: BLE001 - one route's transport error fails that route only
            status, payload = None, {"error": f"{type(error).__name__}: {str(error)[:300]}"}
        row = {"route": route, "path": path, "user": who, "role": role_of(users[who], role_actions), "status": status}
        messages = [value for value in find_values(payload, "") if isinstance(value, str) and AWS_DENIED.search(value)]
        if messages:
            action = AWS_ACTION.search(messages[0])
            failed.append({**row, "aws_action": action.group(1) if action else "not named by AWS",
                           "aws_message": messages[0]})
        elif status is not None and 200 <= status < 300:
            answers[path] = payload
            passed.append(row)
        elif status is not None and refusal_code(payload):
            passed.append({**row, "refusal": refusal_code(payload)})
        else:
            failed.append({**row, "body": json.dumps(payload, default=str)[:300]})
    receipt = {"at": ctx.clock.now().isoformat(), "passed": passed, "skipped": skipped, "failed": failed,
               "unavailable_users": unavailable}
    runner.write_receipt(ctx.live.root / ctx.config["live_runner"]["receipts_dir"] / "smoke" / "read-routes.json",
                         receipt)
    return receipt


def read_route_line(result: dict) -> str:
    """Return the one-line summary of the read-route calls."""
    if not result["failed"]:
        return f"read routes: {len(result['passed'])} called, {len(result['skipped'])} skipped"
    return "; ".join(f"GET {row['route']} as {row['role']} ({row['user']}): "
                     + (f"AccessDenied {row['aws_action']}: {row['aws_message']}" if "aws_message" in row
                        else f"{row['status']} {row['body']}") for row in result["failed"])


def smoke_with_read_routes(ctx: Context, line: str, contract: dict | None = None) -> str:
    """The try-agent line, failed (SMOKE REPORT) when a read route fails; an unrun route smoke is UNKNOWN."""
    try:
        result = read_route_smoke(ctx, contract)
    except Exception as error:  # noqa: BLE001 - report mode: an unrun smoke is UNKNOWN, never a pass
        return f"SMOKE UNKNOWN read-routes not called: {type(error).__name__}: {str(error)[:300]} [try-agent: {line}]"
    if result["failed"]:
        return f"SMOKE REPORT read-routes {read_route_line(result)} [try-agent: {line}]"
    return f"{line} [{read_route_line(result)}]"


def smoke(session, config: dict, *, sign_in: Callable = browser_token, clock=None, respawn: bool = True,
          run: Callable = subprocess.run) -> str:
    """One governed call (Try the agent as the builder test user), then every read route once (T9.7), after a deploy;
    never raises (report mode).

    host.py runs without Playwright: the browser sign-in then runs in ``uv run --with playwright`` (this file's
    ``smoke`` command), the way the acceptance checks run, and its one SMOKE line is returned."""
    try:
        live = LiveState(session, config)
        url = live.output(config["stacks"]["console"], "ConsoleUrl").rstrip("/")
        tokens = Tokens(config["np_acceptance"]["users"], url, sign_in=sign_in)
        ctx = Context(session=session, config=config, live=live, console=Console(url, tokens),
                      clock=clock or runner.SystemClock(), identity={}, run="smoke")
        with runner.timed("smoke-sign-in"):
            tokens("builder")  # the call's own sign-in, made first so its time is its own (Tokens keeps the token)
        return smoke_with_read_routes(ctx, smoke_attempts(ctx, config["np_acceptance"]["try_prompt"]))
    except ModuleNotFoundError as error:  # raised at sign-in, before the one call is sent
        if error.name != "playwright" or not respawn:
            return f"SMOKE UNKNOWN try-agent not called: {type(error).__name__}: {str(error)[:300]}"
        return smoke_in_subprocess(run)
    except Exception as error:  # noqa: BLE001 - report mode: an unrun smoke is UNKNOWN, never a pass
        return f"SMOKE UNKNOWN try-agent not called: {type(error).__name__}: {str(error)[:300]}"


def canary(session, config: dict, console: Console, *, clock=None) -> str:
    """DR32: after a hub publish, one Try-the-agent call must answer 200 with the agent's declared JSON; otherwise one
    CANARY FLAG line with the request id. Report only: the published head stays (no automatic rollback)."""
    try:
        ctx = Context(session=session, config=config, live=LiveState(session, config), console=console,
                      clock=clock or runner.SystemClock(), identity={}, run="canary")
        call = try_call(ctx, config["np_acceptance"]["try_prompt"])
    except Exception as error:  # noqa: BLE001 - report mode: an unrun canary is a FLAG, never a pass
        return f"CANARY FLAG try-agent not called: {type(error).__name__}: {str(error)[:300]}"
    if call["declared_json"]:
        return f"CANARY PASS try-agent 200 with the declared JSON (request {call['request_id']})"
    return (f"CANARY FLAG try-agent {call['status']} {call['code'] or 'no refusal code'} (request {call['request_id']}): "
            f"the answer is not the declared JSON {config['np_acceptance']['answer_keys']}; the new head stays "
            f"published, check model_request.max_tokens against model-limits.yaml. Answer: {call['answer_head']!r}")


SMOKE_COMMAND = ("uv", "run", "--no-sync", "--with", "playwright", "python", str(Path(__file__).resolve()), "smoke",
                 "--run", "smoke")


def smoke_in_subprocess(run: Callable = subprocess.run) -> str:
    """Run the try-agent smoke in a subprocess; return its SMOKE line (UNKNOWN when it could not run)."""
    try:
        done = run(list(SMOKE_COMMAND), cwd=ROOT, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"SMOKE UNKNOWN try-agent not called: {' '.join(SMOKE_COMMAND[:6])}: {type(error).__name__}: {error}"
    for item in (done.stderr or "").splitlines():
        if item.startswith("TIMING "):  # the child's phases (AIGP_TIMINGS is inherited)
            print(item, file=sys.stderr)
    line = next((item for item in reversed(done.stdout.splitlines()) if item.startswith("SMOKE ")), None)
    return line or (f"SMOKE UNKNOWN try-agent not called: {' '.join(SMOKE_COMMAND[:6])} exited {done.returncode}: "
                    + (done.stderr or done.stdout).strip()[-300:])


# --- X-8 milestone receipt ----------------------------------------------------------------------------------

def plan_gaps(text: str) -> tuple[list[dict], dict[int, str]]:
    """Section 20 of the plan: the Demo and Both gaps, and the demo-scope list entries by gap number."""
    section = text.split("## 20. Gap coverage", 1)[1].split("\n## ", 1)[0]
    gaps = [{"gap": int(number), "title": title.strip(), "blocks": blocks}
            for number, title, blocks in re.findall(r"^\| (\d+) \| (.+?) \| (Demo|Both) \|", section, re.M)]
    scope: dict[int, str] = {}
    for line in section.split("**Demo-scope list**", 1)[-1].splitlines():
        entry = re.match(r"^\d+\. (Gaps? ([\d, ]+):.*)$", line.strip())
        if entry:
            for number in re.findall(r"\d+", entry.group(2)):
                scope[int(number)] = entry.group(1)
    return gaps, scope


def collect_ids(value, found=None) -> list[str]:
    """Collect the request, trace and execution IDs nested in a value."""
    found = [] if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            if ID_KEYS.search(str(key)) and isinstance(item, str) and item:
                found.append(item)
            collect_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            collect_ids(item, found)
    return list(dict.fromkeys(found))


def milestone(wave_dir: Path, accept_dir: str, runs: list[str], plan_text: str, required_runs: int) -> dict:
    """The X-8 milestone receipt; green needs at least ``required_runs`` runs (np.toml ``milestone_runs``)."""
    steps = []
    for path in sorted((wave_dir / "checks").glob("*.json")):
        receipt = json.loads(path.read_text())
        # Batch check receipts carry "result" (np_acceptance, older np_console) or "status" (live np_console).
        steps.append({"run": "batch", "check": receipt.get("check", path.stem),
                      "result": receipt.get("result", receipt.get("status")),
                      "receipt": f"checks/{path.name}", "ids": collect_ids(receipt.get("evidence"))})
    by_run: dict[str, list[dict]] = {}
    for run in runs:
        for path in sorted((wave_dir / accept_dir / run).glob("*.json")):
            receipt = json.loads(path.read_text())
            by_run.setdefault(run, []).append(receipt)
            # A receipt counts for the gaps it recorded and those CHECKS maps to its check now (T7.6), so a PASS
            # written before its gap was mapped (the 16 Nov registry-gate) needs no rerun.
            mapped = CHECKS[receipt["check"]][1] if receipt.get("check") in CHECKS else ()
            steps.append({"run": run, "check": receipt["check"], "result": receipt["result"],
                          "receipt": f"{accept_dir}/{run}/{path.name}#{receipt['receipt_digest']}",
                          "ids": collect_ids(receipt), "gaps": sorted({*receipt.get("gaps", []), *mapped})})
    gaps, scope = plan_gaps(plan_text)
    coverage = []
    for gap in gaps:
        receipts = [step["receipt"] for step in steps if gap["gap"] in step.get("gaps", []) and step["result"] == "PASS"]
        coverage.append({**gap, "receipts": receipts, "demo_scope": scope.get(gap["gap"]),
                         "status": "receipt" if receipts else "demo-scope" if gap["gap"] in scope else "open"})
    def excused(item: dict) -> bool:
        """NOT_APPLICABLE is green only for a check its recorded edition turns off (a production edition needs PASS)."""
        return item["result"] == "NOT_APPLICABLE" and item["check"] in not_applicable(
            (item.get("evidence") or {}).get("edition"))

    green = {run: run in by_run and {item["check"] for item in by_run[run]} == set(CHECKS)
             and all(item["result"] == "PASS" or excused(item) for item in by_run[run]) for run in runs}
    calls = [call for items in by_run.values() for item in items for call in item.get("gateway_calls", [])]
    text = json.dumps(list(by_run.values()))
    gateway = {"calls": len(calls), "retries": sum(call.get("attempts", 1) - 1 for call in calls),
               "status_503": sum(call.get("status") == 503 for call in calls),
               "reconciliation_required": text.count("reconciliation_required")}
    releases = {item.get("pre_release") for items in by_run.values() for item in items}
    runs_green = (len(runs) >= required_runs and all(green.values()) and len(releases) == 1
                 and not (gateway["retries"] or gateway["status_503"] or gateway["reconciliation_required"]))
    return {"schema_version": "aigp.x8-milestone.v2", "runs": runs, "required_runs": required_runs, "steps": steps, "gaps": coverage,
            # Open gaps are listed, never a reason to stop or to fail the exit code (owner 2026-11-13).
            "missing_gaps": [gap["gap"] for gap in coverage if gap["status"] == "open"], "not_applicable": sorted(
                {item["check"] for items in by_run.values() for item in items if excused(item)}),
            "green_runs": {"green": runs_green, "per_run": green, "pre_releases": sorted(map(str, releases))},
            "gateway": gateway}


# --- CLI ----------------------------------------------------------------------------------------------------

def hub_publisher(session, config: dict, tokens: Callable[[str], str], root: Path = ROOT):
    """``use_case_kit.hub_publish`` with a hub document, signed in as the scripted ``controller`` test user.

    The controller is a ``console-admin`` test user; ``use_case_kit.read_token`` still checks the token's scope, group
    and expiry, and the owner is never prompted.
    """
    settings = config["np_acceptance"]

    def publish(document: dict) -> dict:
        path = root / "build/np-acceptance-hub.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        return use_case_kit.hub_publish(session, argparse.Namespace(
            environment=config["environment"], region=config["region"], console_stack=config["stacks"]["console"],
            hookup_stack=settings["hookup_stack"],
            profiles_stack=settings["profiles_stack"], hub_file=path), prompt=lambda _prompt: tokens("controller"))
    return publish


def main(argv=None) -> int:
    """Parse the command line, run the chosen checks and write their receipts; return the exit code."""
    import boto3

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("check", choices=[*CHECKS, "all", "milestone", "smoke"])
    parser.add_argument("--run", required=True, help="Run label, e.g. run-1; receipts go to <wave>/<receipts>/<run>/")
    parser.add_argument("--runs", default="", help="milestone: the run labels, comma-separated (np.toml milestone_runs sets how many)")
    parser.add_argument("--change", choices=CHANGE_CHECKS, help="all: the round's change type; selects its checks")
    parser.add_argument("--environment", required=True, help="Environment data file apps/console/infra/config/<name>.toml")
    args = parser.parse_args(argv)
    if args.check == "all" and not args.change:
        parser.error(f"all needs --change {{{','.join(CHANGE_CHECKS)}}}: only a promotion runs every check")
    config = runner.load_config(args.environment)
    settings = config["np_acceptance"]
    if args.check == "milestone":
        wave_dir = ROOT / config["live_runner"]["receipts_dir"] / settings["wave"]
        runs = [run for run in args.runs.split(",") if run] or [args.run]
        body = milestone(wave_dir, settings["receipts"], runs, PLAN.read_text(encoding="utf-8"),
                         settings["milestone_runs"])
        written = runner.write_receipt(wave_dir / settings["receipts"] / f"x8-milestone-{'-'.join(runs)}.json", body)
        print(json.dumps({"green_runs": written["green_runs"], "missing_gaps": written["missing_gaps"],
                          "gateway": written["gateway"], "receipt_digest": written["receipt_digest"]}, indent=2))
        return 0 if written["green_runs"]["green"] else 1
    session = boto3.Session(region_name=config["region"])
    runner.install_guards(session, config)
    if args.check == "smoke":  # host.py's post-deploy smoke, in an environment with Playwright
        line = smoke(session, config, respawn=False)
        print(line)
        return 0 if line.startswith("SMOKE PASS") else 1
    clock = runner.SystemClock()
    identity = session.client("sts", config=runner.CLIENT_CONFIG).get_caller_identity()
    runner.report(runner.preflight(config, identity=identity, region=session.region_name,
                                   credential_expiry=runner.credential_expiry(session),
                                   credential_method=runner.credential_method(session), clock=clock,
                                   deploys=False))  # acceptance deploys nothing: a moved HEAD is reported (#606)
    session = SharedSession(session)  # the read-only pool creates clients from its threads
    live = LiveState(session, config)
    live.probe()
    url = live.output(config["stacks"]["console"], "ConsoleUrl").rstrip("/")
    tokens = Tokens(settings["users"], url)
    ctx = Context(session=session, config=config, live=live, console=Console(url, tokens), clock=clock,
                  identity=identity, run=args.run)
    return run_round(ctx, round_plan(args.change) if args.check == "all" else {args.check: None})


if __name__ == "__main__":
    raise SystemExit(main())
