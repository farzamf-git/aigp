"""Platform observability view (/v1/observer/platform), findings, reviewer pools and telemetry views (plan WP OBS-1)."""
import json
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from aigp_console_api import observability_plane as plane
from aigp_console_api import operations
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.contracts import ScopeRef, utc_now
from aigp_console_api.enterprise_insights_contracts import (
    AttentionItem,
    ConsumerOperationalEvidence,
    ConsumerOperationalMetric,
    CostCategorySummary,
    EnterpriseAttention,
    EnterpriseInsights,
    LedgerCostObservation,
)
from aigp_console_api.main import create_app
from aigp_console_api.operations_contracts import AssetOwnership
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState

APP = "application:reference"
HEADERS = {"X-AIGP-Subject": "observer:one", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*"}
CONFIG = plane.ObserverConfig(region="us-west-2")
TRACE = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def scope(ref, name=None):
    """An application scope reference for tests."""
    return ScopeRef(scope_type="application", safe_ref=ref, display_name=name or ref, security_domain_ref="security-domain:test")


def owner(lob, **tags):
    """Asset ownership tagged with the given line of business."""
    return AssetOwnership(project="p", layer="application", purpose="operational", source_ref="source:test",
                          tags={"aigp:lob": lob, **tags})


def insight(ref, *, severity=None, cost=True, requests=0, errors=0):
    """Enterprise insights for one application with the given attention, cost and traffic."""
    now = utc_now()
    base = EnterpriseInsights.model_construct(observed_at=now, application_ref=ref, runtime_infrastructure=(),
        consumer_operations=(), attention=EnterpriseAttention(items=(), counts_by_severity={}, source="test:fake"))
    items = (AttentionItem(attention_ref="attention:1", resource_ref="resource:1", application_ref=ref, severity=severity,
        category="health", reason="degraded", next_path="/observability", source="test:fake"),) if severity else ()
    ledger = (LedgerCostObservation(observation_ref="cost:1", resource_ref="resource:1", application_ref=ref,
        environment="environment:reference", kind="priced-usage", amount=Decimal("1.25"), currency="USD",
        window_start=now - timedelta(hours=2), window_end=now - timedelta(hours=1), source="ledger:test",
        observed_at=now - timedelta(minutes=30), expires_at=now + timedelta(hours=1), trace_ref=f"trace:{TRACE}"),) if cost else ()
    metrics = tuple(ConsumerOperationalMetric(measurement_ref=f"metric:{name}", resource_ref="resource:1", application_ref=ref,
        canonical_application_ref=ref, environment="environment:reference", authority_scope_ref=ref, metric=name,
        value=Decimal(value), unit="Count", statistic="Sum", window_start=now - timedelta(minutes=10),
        window_end=now - timedelta(minutes=5), observed_at=now - timedelta(minutes=1), expires_at=now + timedelta(minutes=30),
        source="metrics:test", evidence_class="local-deterministic", billing_class="application-usage", status="fresh",
        coverage="complete") for name, value in (("requests", requests), ("errors", errors)) if requests)
    finops = type("FinOps", (), {"items": ledger, "categories": (CostCategorySummary(kind="priced-usage", currency="USD",
        amount=Decimal("1.25"), status="observed", observation_count=1, reason="ledger"),) if cost else ()})()
    operations_evidence = (ConsumerOperationalEvidence(application_ref=ref, environment="environment:reference",
        metrics=metrics, source="metrics:test"),) if metrics else ()
    return base.model_copy(update={"attention": base.attention.model_copy(update={"items": items}),
                                   "finops": finops, "consumer_operations": operations_evidence})


def test_unpermitted_scope_is_not_counted_and_filters_narrow():
    scopes = [scope("application:a"), scope("application:b"), scope("application:c")]
    ownership = {"application:a": owner("retail"), "application:b": owner("retail"), "application:c": owner("markets")}
    fakes = {"application:a": insight("application:a", severity="critical"), "application:c": insight("application:c", cost=False)}
    view = plane.platform_view(scopes, fakes.get, ownership, lambda ref: 1, CONFIG)
    assert [row.application_ref for row in view.rows] == ["application:a", "application:c"]
    assert view.lobs == ("markets", "retail")
    assert [row.application_ref for row in plane.platform_view(scopes, fakes.get, ownership, lambda _: 0, CONFIG, lob="markets").rows] == ["application:c"]
    assert [row.application_ref for row in plane.platform_view(scopes, fakes.get, ownership, lambda _: 0, CONFIG, use_case="application:a").rows] == ["application:a"]
    first, third = view.rows
    assert first.health == "critical" and first.alarms == 1 and first.cost_as_of is not None
    assert third.health == "unknown" and third.cost == () and third.cost_as_of is None and third.quality_status == "unknown"


def test_quality_is_parsed_error_rate_and_links_open_native_views():
    view = plane.platform_view([scope(APP)], {APP: insight(APP, requests=200, errors=5)}.get, {APP: owner("retail")}, lambda _: 0, CONFIG)
    row = view.rows[0]
    assert abs(row.error_rate - Decimal("0.025")) < Decimal("0.0001") and row.quality_status == "observed"
    kinds = {link.kind: link.url for link in (*view.links, *row.links)}
    assert set(kinds) == {"logs-insights", "xray-traces", "agentcore-observability", "metrics", "xray-trace"}
    assert all(url.startswith("https://us-west-2.console.aws.amazon.com/cloudwatch/home?region=us-west-2#") for url in kinds.values())
    assert kinds["xray-trace"].endswith("#xray:traces/1-0af76519-16cd43dd8448eb211c80319c")
    unconfigured = plane.platform_view([scope(APP)], {APP: insight(APP)}.get, {}, lambda _: 0, plane.ObserverConfig(region=None))
    assert unconfigured.links == () and unconfigured.rows[0].links == () and unconfigured.links_reason


@pytest.mark.parametrize("value, expected", [
    (TRACE, "1-0af76519-16cd43dd8448eb211c80319c"), ("0af7651916cd43dd8448eb211c80319c", "1-0af76519-16cd43dd8448eb211c80319c"),
    ("trace:1-5759e988-bd862e3fe1be46a994272793", "1-5759e988-bd862e3fe1be46a994272793"), ("not-a-trace", None), ("", None)])
def test_trace_ids_normalise_to_xray(value, expected):
    assert plane.xray_trace_id(value) == expected


def test_telemetry_views_plan_per_lob_and_use_case():
    rows = plane.platform_view([scope("application:a"), scope("application:b")], {"application:a": insight("application:a"),
        "application:b": insight("application:b")}.get, {"application:a": owner("retail", **{"aigp:log-group-prefix": "/aws/bedrock-agentcore/runtimes/a"}),
        "application:b": owner("retail")}, lambda _: 0, CONFIG).rows
    plan = plane.telemetry_views(rows, {"application:a": owner("retail", **{"aigp:log-group-prefix": "/aws/bedrock-agentcore/runtimes/a"})}, CONFIG)
    assert [item.name for item in plan.dashboards] == ["aigp-retail-a", "aigp-retail-b", "aigp-retail"]
    assert len(plan.dashboards[-1].body["widgets"]) == 2
    assert [item.application_ref for item in plan.subscriptions] == ["application:a"]
    assert plan.digest == plane.telemetry_views(rows, {"application:a": owner("retail", **{"aigp:log-group-prefix": "/aws/bedrock-agentcore/runtimes/a"})}, CONFIG).digest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_SOURCE_REVISION", "commit:test")
    monkeypatch.setenv("AIGP_OBSERVER_REGION", "us-west-2")
    for name in ("AIGP_CONSOLE_ADOPTION_FACTORY", "AIGP_CONSOLE_ASSISTANT_MODEL_ID", "AIGP_CONSOLE_EVENT_BUS",
                 "AIGP_OBSERVER_DASHBOARDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AIGP_CONSOLE_REVIEWER_POOLS", json.dumps({APP: ["subject:observer:one", "console-reviewer"]}))
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    return state, TestClient(create_app(state))


def test_platform_route_counts_only_permitted_scopes(client):
    state, http = client
    view = http.get("/v1/observer/platform", headers=HEADERS)
    assert view.status_code == 200, view.text
    assert APP in {row["application_ref"] for row in view.json()["rows"]}
    narrowed = http.get("/v1/observer/platform", headers={**HEADERS, "X-AIGP-Scopes": "application:other"})
    assert narrowed.status_code == 200 and narrowed.json()["rows"] == []
    assert http.get("/v1/observer/platform", headers={**HEADERS, "X-AIGP-Actions": "build:read"}).status_code == 403
    link = http.get("/v1/observer/trace-link", params={"trace": TRACE}, headers=HEADERS).json()
    assert link["url"].endswith("#xray:traces/1-0af76519-16cd43dd8448eb211c80319c")


def test_seeded_review_task_needs_a_reviewer_in_the_pool(client, monkeypatch):
    """Race fix L2: scope and hitl:decide are not enough; the pool decides who reviews."""
    state, http = client
    review = plane.seeded_review_task(APP)
    state.reviews[review.review_ref] = review
    monkeypatch.setenv("AIGP_CONSOLE_HITL_RESOLVER", "fixture:resolver")

    class Resolver:
        def resolve(self, **kwargs):
            updated = kwargs["review"].model_copy(update={"state": "approved"})
            state.reviews[updated.review_ref] = updated
            return updated
    monkeypatch.setattr(operations, "load_extension", lambda _: Resolver())
    outsider = {**HEADERS, "X-AIGP-Subject": "observer:two"}
    item = http.get(f"/v1/operations/hitl?application_ref={APP}", headers=outsider).json()[0]
    assert item["review"]["task_type"] == "observer-seeded-review" and not item["can_decide"]
    request = {"expected_digest": item["digest"], "decision": "approve", "reason": "Reviewed the seeded task"}
    route = f"/v1/operations/hitl/{review.review_ref}/decisions"
    denied = http.post(route, json=request, headers={**outsider, "Idempotency-Key": "seed:1"})
    assert denied.status_code == 403 and denied.json()["detail"]["code"] == "reviewer_pool_denied"
    assert state.reviews[review.review_ref].state == "pending"
    assert http.get(f"/v1/operations/hitl?application_ref={APP}", headers=HEADERS).json()[0]["can_decide"]
    approved = http.post(route, json=request, headers={**HEADERS, "Idempotency-Key": "seed:2"})
    assert approved.status_code == 200 and state.reviews[review.review_ref].state == "approved"


def test_reviewer_pool_fails_closed_without_a_pool(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_REVIEWER_POOLS", "{}")
    principal = type("P", (), {"identity": type("I", (), {"subject_key": "observer:one", "roles": ("console-reviewer",)})()})()
    assert not plane.in_reviewer_pool(principal, APP)
    monkeypatch.setenv("AIGP_CONSOLE_REVIEWER_POOLS", json.dumps({APP: ["console-reviewer"]}))
    assert plane.in_reviewer_pool(principal, APP)
    monkeypatch.setenv("AIGP_CONSOLE_REVIEWER_POOLS", json.dumps({APP: "console-reviewer"}))
    with pytest.raises(RuntimeError):
        plane.reviewer_pools()


def test_finding_is_a_record_with_an_eventbridge_event(client, monkeypatch):
    state, http = client
    body = {"application_ref": APP, "severity": "warning", "summary": "Latency rose after the release", "trace_ref": f"trace:{TRACE}"}
    headers = {**HEADERS, "Idempotency-Key": "finding:1"}
    assert http.post("/v1/observer/findings", json=body, headers=headers).status_code == 503
    assert not state.findings
    sent = []

    class Bus:
        def dispatch(self, *, operation, detail):
            sent.append((operation, detail))
            return "eventbridge:11111111-2222-3333-4444-555555555555"
    monkeypatch.setattr("aigp_console_api.observability_routes.dispatcher_from_environment", lambda: Bus())
    created = http.post("/v1/observer/findings", json=body, headers=headers)
    assert created.status_code == 201, created.text
    assert created.json()["event_ref"].startswith("eventbridge:") and sent[0][0] == plane.FINDING_EVENT
    assert "summary" not in sent[0][1] and sent[0][1]["finding_ref"] == created.json()["finding_ref"]
    assert http.post("/v1/observer/findings", json=body, headers=headers).json() == created.json() and len(sent) == 1
    assert http.post("/v1/observer/findings", json={**body, "severity": "info"}, headers=headers).status_code == 409
    assert [item["finding_ref"] for item in http.get("/v1/observer/findings", headers=HEADERS).json()] == [created.json()["finding_ref"]]
    assert http.get("/v1/observer/findings", headers={**HEADERS, "X-AIGP-Scopes": "application:other"}).json() == []
    assert http.post("/v1/observer/findings", json=body, headers={**headers, "X-AIGP-Actions": "fleet:read"}).status_code == 403


def test_executor_creates_the_reviewed_views_only(client, monkeypatch):
    state, http = client
    plan = http.get("/v1/execute/telemetry-views", headers=HEADERS)
    assert plan.status_code == 200, plan.text
    digest = plan.json()["digest"]
    assert http.post("/v1/execute/telemetry-views", json={"expected_digest": "sha256:" + "0" * 64}, headers=HEADERS).status_code == 409
    assert http.post("/v1/execute/telemetry-views", json={"expected_digest": digest}, headers=HEADERS).status_code == 503
    written = []
    monkeypatch.setenv("AIGP_OBSERVER_DASHBOARDS", "cloudwatch")

    class Writer:
        def put(self, name, body):
            written.append(name)
    monkeypatch.setattr("aigp_console_api.providers.aws.observability.dashboard_writer", Writer)
    result = http.post("/v1/execute/telemetry-views", json={"expected_digest": digest}, headers=HEADERS)
    assert result.status_code == 200 and tuple(written) == tuple(result.json()["dashboards"]) and written
    assert http.post("/v1/execute/telemetry-views", json={"expected_digest": digest},
                     headers={**HEADERS, "X-AIGP-Actions": "execute:read"}).status_code == 403


def _prompt_log_masking():
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[4]
    masking = yaml.safe_load((root / "apps/console/infra/config/target-observability.yaml").read_text())["masking"]
    return root, masking


def test_a_template_that_masks_a_prompt_log_group_fails_the_gate():
    """T-obs-2, decision S5: the Control masking route owns the live policy, so no stack deploy may set or undo it."""
    import yaml

    class Loader(yaml.SafeLoader):
        pass

    Loader.add_multi_constructor("!", lambda loader, suffix, node: {suffix: (
        loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else loader.construct_sequence(node)
        if isinstance(node, yaml.SequenceNode) else loader.construct_mapping(node))})
    root, masking = _prompt_log_masking()
    found = []
    for path in sorted((root / "apps/console/infra/templates").glob("*.yaml")):
        for name, resource in (yaml.load(path.read_text(), Loader=Loader).get("Resources") or {}).items():
            props = resource.get("Properties") or {}
            if resource.get("Type") == "AWS::Logs::LogGroup" and props.get("LogGroupName") in masking["log_groups"]:
                found.append((path.name, name, "DataProtectionPolicy" in props))
    assert found == [("bedrock-invocation-logging.yaml", "InvocationLogGroup", False)]


def test_the_masking_route_writes_a_receipt_whose_read_back_matches(monkeypatch):
    from aigp_console_api.providers.aws import log_masking

    _root, masking = _prompt_log_masking()
    group, identifiers = masking["log_groups"][0], masking["identifiers"]

    class Logs:
        document = None

        def get_data_protection_policy(self, logGroupIdentifier):  # noqa: N803
            return {"logGroupIdentifier": logGroupIdentifier, **({"policyDocument": self.document} if self.document else {})}

        def put_data_protection_policy(self, logGroupIdentifier, policyDocument):  # noqa: N803
            self.document = policyDocument

    fake = Logs()
    real = log_masking.apply_masking
    monkeypatch.setattr(log_masking, "apply_masking", lambda g, i: real(g, i, client=fake))
    state = ConsoleState()
    http = TestClient(create_app(state))
    body = {"log_group": group, "identifiers": identifiers}
    assert http.post("/v1/control/log-masking", json={**body, "log_group": "/aws/lambda/x"}, headers=HEADERS).status_code == 422
    receipt = http.post("/v1/control/log-masking", json=body, headers=HEADERS).json()
    assert receipt["attributes"]["before"] is None and receipt["attributes"]["approver"]
    assert receipt["attributes"]["after"] == log_masking.masking_policy(tuple(identifiers))
    assert state.evidence[receipt["evidence_ref"]].attributes["after"]["Statement"][1]["Operation"] == {"Deidentify": {"MaskConfig": {}}}


RUNTIME_ARN = f"arn:aws:bedrock-agentcore:us-west-2:{'1' * 12}:runtime/probe_runtime-EXAMPLEr01"  # any account


def test_agentcore_session_link_is_built_from_region_runtime_and_session_parts():
    config = plane.ObserverConfig(region="us-west-2")
    by_arn = plane.agentcore_session_link(config, RUNTIME_ARN, "session-1")
    by_id = plane.agentcore_session_link(config, "probe_runtime-EXAMPLEr01", "session-1")
    assert by_arn == by_id and by_arn.kind == "agentcore-session"
    assert by_arn.url == ("https://us-west-2.console.aws.amazon.com/cloudwatch/home?region=us-west-2#gen-ai-observability"
                          "/agent-core/agent-alias/probe_runtime-EXAMPLEr01/endpoint/DEFAULT/agent/probe_runtime"
                          "/session/session-1")
    other = plane.ObserverConfig(region="eu-west-1", console_url_template="https://{region}.example.test/cw?r={region}")
    assert plane.agentcore_session_link(other, "probe_runtime-EXAMPLEr01", "s").url.startswith(
        "https://eu-west-1.example.test/cw?r=eu-west-1#")


@pytest.mark.parametrize(("region", "runtime", "session"), [
    (None, RUNTIME_ARN, "s"),                                        # no Region: no link
    ("eu-west-1", RUNTIME_ARN, "s"),                                 # another Region's runtime: no guessed link
    ("us-west-2", "not a runtime", "s"),
    ("us-west-2", RUNTIME_ARN, "bad/../session"),
])
def test_agentcore_session_link_fails_closed(region, runtime, session):
    with pytest.raises(ValueError):
        plane.agentcore_session_link(plane.ObserverConfig(region=region), runtime, session)


def test_session_link_route_and_a_bad_template_refuse(client, monkeypatch):
    _state, http = client
    monkeypatch.setenv("AIGP_OBSERVER_REGION", "us-west-2")
    ok = http.get("/v1/observer/session-link", params={"runtime": RUNTIME_ARN, "session_id": "s-1"}, headers=HEADERS)
    assert ok.status_code == 200 and ok.json()["url"].endswith("/session/s-1")
    bad = http.get("/v1/observer/session-link", params={"runtime": "x", "session_id": "s-1"}, headers=HEADERS)
    assert bad.status_code == 422
    denied = http.get("/v1/observer/session-link", params={"runtime": RUNTIME_ARN, "session_id": "s"},
                      headers={**HEADERS, "X-AIGP-Actions": "build:read"})
    assert denied.status_code == 403
    monkeypatch.setenv("AIGP_OBSERVER_CONSOLE_URL_TEMPLATE", "http://{region}.example.test")
    with pytest.raises(RuntimeError):
        plane.ObserverConfig.from_environment()
