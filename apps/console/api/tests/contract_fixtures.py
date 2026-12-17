"""DR30: contract fixtures generated from the real producers, never written by hand.

Each fixture is what a producer's own code emits; the consumer tests load it, and ``test_contracts.py`` fails when
a committed fixture's shape differs from what the producer emits now, or when a consumer reads a key the
producer's schema does not define. Regenerate after a producer change:

    uv run python -m apps.console.api.tests.contract_fixtures
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
FIXTURES = Path(__file__).parent / "fixtures/contracts"
SIBLING = ROOT.parent / "onboarding-agent"
# The producer schema each fixture is checked against.
SCHEMAS = {
    "hookup-flow-output": ROOT / "apps/console/infra/templates/hookup-flow.output.schema.json",
    "try-agent-view": ROOT / "apps/console/api/src/aigp_console_api/try_agent_view.schema.json",
    "pause-state": ROOT / "apps/console/api/src/aigp_console_api/pause_state.schema.json",
    "check-receipts": ROOT / "apps/console/infra/tools/check_receipt.schema.json",
    "registry-record": ROOT / "sdk/runtime/src/agentic_harness/control_plane/registry/registration/registry_record.schema.json",
}


def load(name: str):
    """Read one committed contract fixture by name."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def hookup_flow_output() -> dict:
    """The HookupFlow execution output: the real ReadBack Lambda step, then the ASL walker to HookedUp."""
    from apps.console.api.tests import test_hookup_flow as hf
    from apps.console.api.tests import test_hookup_flow_asl as asl

    table = hf.flow.ApprovalTable(hf.FakeTable())
    deps = hf.lambda_deps(table)
    hf.approve(table)
    payload = hf.hookup_lambda.dispatch({
        **hf.IDS, "release_seq": 2, "attempt_seq": 1, "account_id": "111122223333", "step": "read_back",
        "expected_fact_digests": hf.EXPECTED,
        "stack": {"Stacks": [{"Outputs": [{"OutputKey": "DataKey", "OutputValue": hf.DATA_KEY}]}]}}, deps)
    fakes = {key: list(value) for key, value in asl.HAPPY.items()} | {"ReadBack": [{"Payload": payload}]}
    _visited, outcome, data = asl.run(fakes)
    assert outcome == "Succeeded", outcome
    return data


def agent_bodies() -> dict:
    """The onboarding agent's own replies (agent.py ask): an answer and a Gateway refusal.

    Without the pinned sibling checkout (CI) the committed bodies stand in; the route wrapping is still regenerated."""
    from tests.onboarding_agent_kit import pinned_kit

    if not pinned_kit():
        return {kind: json.loads(view["answer"]) for kind, view in load("try-agent-view").items()}
    sys.path.insert(0, str(SIBLING / "src"))
    try:
        from onboarding_agent.agent import OnboardingAgent

        from agentic_harness.control_plane.gateway.errors import InferenceError

        spec = importlib.util.spec_from_file_location("onboarding_agent_fakes", SIBLING / "tests/fakes.py")
        fakes = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fakes)
    finally:
        sys.path.remove(str(SIBLING / "src"))
    docs = [{"doc_id": "installation", "text": "Use Python 3.12 or newer and uv."}]
    reply = json.dumps({"answer": "Python 3.12 or newer.", "citations": ["installation"], "fact": "3.12"})

    def ask(model):
        gateway = fakes.FakeGateway([fakes.tool_result(docs)], [model])
        agent = OnboardingAgent(fakes.SETTINGS, gateway, fakes.FakeMemory(), stage=fakes.STAGE)
        return agent.ask("Which Python?", actor_id="a", session_id="s", request_id="req-1")

    return {"answer": ask(fakes.model_reply(reply)),
            "refusal": ask(InferenceError("gateway inference failed (HTTP 403; code=ADMISSION_DENIED)"))}


def try_agent_views(bodies: dict) -> dict:
    """POST /v1/build/try-agent through the real route, the agent's body as the Gateway's answer."""
    from apps.console.api.tests import test_try_agent_routes as routes

    views = {}
    for kind, body in bodies.items():
        response = routes.client(routes.FakeGateway(text=json.dumps(body))).post(
            "/v1/build/try-agent", json=routes.BODY, headers=routes.TOKEN)
        assert response.status_code == 200, response.text
        views[kind] = response.json()
    return views


def pause_state() -> dict:
    """The executor routes: pause, GET the state, a restore without and with ``expected_version`` (a CAS), then a budget
    cap (``capped``: only the cap record, as the budget check reads it)."""
    import pytest
    from fastapi.testclient import TestClient

    from apps.console.api.tests import test_executor_routes as er

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
        patch.setenv("AIGP_GATEWAY_OVERRIDES_SCHEMA", "v2")  # the budget cap below needs the v2 document
        patch.setattr("aigp_console_api.executor_routes.overrides_publisher", er.Publisher)
        app = er.module.create_app(er.ConsoleState())
        identity = er.PrincipalIdentity(principal_type=er.PrincipalType.HUMAN, subject_key="actor:executor",
                                        identity_provider="local", security_domain_id="security-domain:reference")
        app.dependency_overrides[er.resolve_principal] = lambda: er.ConsolePrincipal(identity, *er.PERSONAS["executor"])
        client = TestClient(app)
        assert client.post("/v1/execute/pause", json=er.body(), headers={"Idempotency-Key": "p"}).status_code == 200
        paused = client.get("/v1/execute/pause", params={"routing_scope": er.SCOPE}).json()
        restore = {"routing_scope": er.SCOPE, "target_ref": "*"}
        unversioned = client.post("/v1/execute/restore", json=restore, headers={"Idempotency-Key": "r0"})
        version = paused["overrides"][0]["version"]
        restored = client.post("/v1/execute/restore", json=restore | {"expected_version": version},
                               headers={"Idempotency-Key": "r1"})
        assert restored.status_code == 200, restored.text
        capped = client.post("/v1/execute/pause", json=er.body("cap_budget", budget_limit_usd="0.000001"),
                             headers={"Idempotency-Key": "c"})
        assert capped.status_code == 200, capped.text
        capped = {**capped.json(), "overrides": [item for item in capped.json()["overrides"]
                                                 if item["target_ref"] == "budget:use_case"]}
    return {"paused": paused, "capped": capped, "restore_without_version": {"status": unversioned.status_code,
                                                          "body": unversioned.json()}, "restored": restored.json()}


def check_receipts(answer_view: dict, pause: dict) -> dict:
    """A batch receipt (np_console), an acceptance receipt, the policy-session receipt (np_acceptance run_check, from a
    hop-2 span with a temporal evaluation) and the budget receipt (the cap and its restore from ``pause``, the executor
    routes' own answers), as written to disk."""
    from apps.console.api.tests import test_np_acceptance as acceptance
    from apps.console.api.tests import test_np_console as console

    with tempfile.TemporaryDirectory() as tmp:
        ctx = acceptance.context(Path(tmp), routes={("POST", "/v1/build/try-agent"): (200, answer_view)})
        accepted = acceptance.np.run_check(ctx, "try-agent")
        traced = acceptance.context(Path(tmp) / "session", routes={("POST", "/v1/build/try-agent"): (
            200, {**answer_view, "request_id": "gw-1"})}, session=acceptance.FakeSession(logs=acceptance.FakeClient(
                paginate_filter_log_events=acceptance.gateway_spans(*acceptance.session_trace(True)))))
        from types import SimpleNamespace
        enforce = SimpleNamespace(edition=acceptance.edition("production"))  # ENFORCE: the span check runs
        real = acceptance.np.use_case_kit.published_bundle
        acceptance.np.use_case_kit.published_bundle = lambda *_, **__: (
            SimpleNamespace(version=1, bundle_ref="hub:np@1"), enforce, b"{}")
        try:
            session = acceptance.np.run_check(traced, "policy-session")
        finally:
            acceptance.np.use_case_kit.published_bundle = real
        before = {**pause["restored"], "overrides": []}
        budgeted = acceptance.context(Path(tmp) / "budget", routes={
            ("GET", "/v1/execute/pause"): [(200, before), (200, pause["capped"]), (200, pause["restored"])],
            ("POST", "/v1/execute/pause"): (200, pause["capped"]),
            ("POST", "/v1/execute/restore"): (200, pause["restored"]),
            ("POST", "/v1/build/try-agent"): [acceptance.refusal("BUDGET_EXCEEDED"), (200, answer_view)]})
        budget = acceptance.np.run_check(budgeted, "budget")
        assert budget["result"] == "PASS", budget["summary"]
        gateway = console.tool.gateway_call("https://gw.example/mcp", None, send=lambda *_: (
            401, {"message": "Unauthorized"}, {"x-amzn-requestid": "req-401"}))
        batch = acceptance.np.runner.write_receipt(Path(tmp) / "checks/B1-auth.json", console.tool.check_receipt(
            "B1-auth", "PASS", "no token -> 401", {"no_token": gateway}))
    return {"batch": batch, "acceptance": accepted, "policy_session": session, "budget": budget}


def registry_record() -> dict:
    """A Lambda tool's record as Build creates it (descriptors.aws_create_record_params, the real producer) and as
    GetRegistryRecord returns it once approved (the service adds recordId and status): the Execution gate's input."""
    from agentic_harness.control_plane.registry import McpServerManifest, RegistrationRequirements
    from agentic_harness.control_plane.registry.registration.descriptors import (
        aws_create_record_params,
    )

    requirements = RegistrationRequirements(
        owner_ref="team-sample", owner_contact="sample@example.com", use_case_ref="use-case:sample", risk_tier="low",
        data_classification="internal", keywords=("onboarding",), artifact_digest="sha256:" + "e" * 64,
        source_revision="abc123", publisher="team-sample")
    manifest = McpServerManifest(
        name="sample.SearchDocsTarget", description="Searches the sample documents.", server_name="use-case.sample/sample.SearchDocsTarget",
        endpoint="https://gw.example/mcp", version="1", requirements=requirements,
        tools=({"name": "search_docs", "description": "Search", "inputSchema": {"type": "object"}},))
    return {**aws_create_record_params("devregistry0001", manifest), "recordId": "rec000000001", "status": "APPROVED"}


def generate() -> dict:
    """Build every contract fixture from the live Console code paths."""
    views = try_agent_views(agent_bodies())
    pause = pause_state()
    return {"hookup-flow-output": hookup_flow_output(), "try-agent-view": views, "pause-state": pause,
            "check-receipts": check_receipts(views["answer"], pause), "registry-record": registry_record()}


def main(fixtures: Path = FIXTURES) -> None:
    """Write the generated contract fixtures as JSON files under the fixtures folder."""
    # A local generator outside pytest (no conftest): the Console API has no auth-mode default since #485.
    os.environ["AIGP_CONSOLE_AUTH_MODE"] = "development"
    fixtures.mkdir(parents=True, exist_ok=True)
    for name, data in generate().items():
        (fixtures / f"{name}.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("wrote", fixtures / f"{name}.json")


if __name__ == "__main__":
    main()
