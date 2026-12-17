"""Platform observability view across use cases (plan WP OBS-1), on the Execute persona's screens.

Reuses the per-application Enterprise insights and aggregates them; it never
widens authority. Native telemetry stays in CloudWatch, X-Ray and AgentCore
Observability: this module only builds links to those views.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException

from aigp_console_api.contracts import IdempotencyRecord, ReviewProjection, ScopeRef, utc_now
from aigp_console_api.enterprise_insights_contracts import EnterpriseInsights
from aigp_console_api.observability_contracts import (
    CostCell,
    DashboardPlan,
    Finding,
    FindingRequest,
    NativeLink,
    PlatformRow,
    PlatformView,
    SubscriptionPlan,
    TelemetryViewsPlan,
)
from aigp_console_api.operations_contracts import AssetOwnership
from aigp_console_api.services import _digest
from aigp_console_api.work import commit_records

FINDING_EVENT = "aigp.observer.finding.raised"
REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
XRAY_ID = re.compile(r"^1-[0-9a-f]{8}-[0-9a-f]{24}$")
W3C_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")
W3C_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
HEALTH_CATEGORIES = frozenset({"runtime", "health", "telemetry"})
RUNTIME_ID = re.compile(r"^([A-Za-z][A-Za-z0-9_]{0,47})-[A-Za-z0-9]{10}$")
RUNTIME_ARN = re.compile(r"^arn:aws[a-z-]*:bedrock-agentcore:([a-z0-9-]+):\d{12}:runtime/([A-Za-z0-9_-]+)$")
SESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,128}$")


@dataclass(frozen=True, slots=True)
class ObserverConfig:
    """Typed platform observability settings; every value has a declared environment override."""
    region: str | None
    lob_tag: str = "aigp:lob"
    log_group_tag: str = "aigp:log-group-prefix"
    dashboard_prefix: str = "aigp"
    metric_namespace: str = "AWS/Bedrock-AgentCore"
    max_rows: int = 50
    # Native console URLs are built from these parts and the Region; deployments may override both.
    console_url_template: str = "https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}"
    # shortcut: the AgentCore session fragment is taken from the CloudWatch GenAI Observability console's own URLs,
    # not from an API contract; override AIGP_OBSERVER_AGENTCORE_SESSION_FRAGMENT if the console changes it.
    agentcore_session_fragment: str = ("gen-ai-observability/agent-core/agent-alias/{runtime_id}/endpoint/{endpoint}"
                                       "/agent/{runtime_name}/session/{session_id}")
    runtime_endpoint: str = "DEFAULT"

    @classmethod
    def from_environment(cls) -> ObserverConfig:
        """Read the settings from their declared environment variables."""
        region = os.getenv("AIGP_OBSERVER_REGION") or os.getenv("AWS_REGION")
        if region is not None and not REGION.match(region):
            raise RuntimeError("AIGP_OBSERVER_REGION must be an AWS Region code")
        defaults = cls(region=region)
        prefix = os.getenv("AIGP_OBSERVER_DASHBOARD_PREFIX", defaults.dashboard_prefix)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", prefix):
            raise RuntimeError("AIGP_OBSERVER_DASHBOARD_PREFIX must be a CloudWatch dashboard name prefix")
        template = os.getenv("AIGP_OBSERVER_CONSOLE_URL_TEMPLATE", defaults.console_url_template)
        if not template.startswith("https://") or "{region}" not in template:
            raise RuntimeError("AIGP_OBSERVER_CONSOLE_URL_TEMPLATE must be an https:// URL with a {region} part")
        return cls(
            region=region,
            lob_tag=os.getenv("AIGP_OBSERVER_LOB_TAG", defaults.lob_tag),
            log_group_tag=os.getenv("AIGP_OBSERVER_LOG_GROUP_TAG", defaults.log_group_tag),
            dashboard_prefix=prefix,
            metric_namespace=os.getenv("AIGP_OBSERVER_METRIC_NAMESPACE", defaults.metric_namespace),
            max_rows=int(os.getenv("AIGP_OBSERVER_MAX_ROWS", str(defaults.max_rows))),
            console_url_template=template,
            agentcore_session_fragment=os.getenv("AIGP_OBSERVER_AGENTCORE_SESSION_FRAGMENT",
                                                 defaults.agentcore_session_fragment),
            runtime_endpoint=os.getenv("AIGP_OBSERVER_RUNTIME_ENDPOINT", defaults.runtime_endpoint),
        )


def console_base(region: str, config: ObserverConfig | None = None) -> str:
    """The AWS console base URL for the Region."""
    return (config or ObserverConfig(region=region)).console_url_template.format(region=region)


def agentcore_session_link(config: ObserverConfig, runtime: str, session_id: str) -> NativeLink:
    """The AgentCore Observability session view of one Runtime session, from the Region, runtime and session id.

    ``runtime`` is the runtime ARN or its id (the Runtime log group ``/aws/bedrock-agentcore/runtimes/<id>-<endpoint>``
    carries the id). An ARN in another Region than the Console's is refused: no cross-Region link is guessed."""
    if config.region is None:
        raise ValueError("No AWS Region is configured, so the AgentCore session link is unavailable.")
    arn = RUNTIME_ARN.match(runtime)
    if arn and arn.group(1) != config.region:
        raise ValueError(f"The runtime is in {arn.group(1)}, not in this Console's Region {config.region}.")
    runtime_id = arn.group(2) if arn else runtime
    name = RUNTIME_ID.match(runtime_id)
    if name is None or not SESSION_ID.match(session_id):
        raise ValueError("Enter a runtime ARN or id (<name>-<10 characters>) and a session id.")
    fragment = config.agentcore_session_fragment.format(runtime_id=runtime_id, runtime_name=name.group(1),
                                                       endpoint=config.runtime_endpoint, session_id=session_id)
    return NativeLink(kind="agentcore-session", label=f"AgentCore session {session_id}",
                      url=f"{console_base(config.region, config)}#{fragment}")


def xray_trace_id(value: str | None) -> str | None:
    """Accept an X-Ray ID, a W3C traceparent or a W3C trace ID; anything else is unknown."""
    if not value:
        return None
    value = value.removeprefix("trace:").strip().lower()
    if XRAY_ID.match(value):
        return value
    match = W3C_TRACEPARENT.match(value)
    trace = match.group(1) if match else value if W3C_TRACE_ID.match(value) else None
    return f"1-{trace[:8]}-{trace[8:]}" if trace else None


def trace_link(config: ObserverConfig, value: str) -> NativeLink | None:
    """An X-Ray trace link, or None when the value is no trace ID or no Region is set."""
    trace = xray_trace_id(value)
    if trace is None or config.region is None:
        return None
    return NativeLink(kind="xray-trace", label=f"X-Ray trace {trace}", url=f"{console_base(config.region, config)}#xray:traces/{trace}")


def dashboard_name(config: ObserverConfig, lob: str | None, application_ref: str | None = None) -> str:
    """The dashboard name for a line of business and optional use case."""
    parts = [config.dashboard_prefix, lob or "unassigned"]
    if application_ref:
        parts.append(application_ref.removeprefix("application:"))
    return re.sub(r"[^A-Za-z0-9_-]", "-", "-".join(parts))[:255]


def platform_links(config: ObserverConfig) -> tuple[NativeLink, ...]:
    """Links to the native platform views; empty when no Region is set."""
    if config.region is None:
        return ()
    base = console_base(config.region, config)
    return (
        NativeLink(kind="logs-insights", label="CloudWatch Logs Insights", url=f"{base}#logsV2:logs-insights"),
        NativeLink(kind="xray-traces", label="X-Ray traces", url=f"{base}#xray:traces/query"),
        NativeLink(kind="agentcore-observability", label="AgentCore Observability", url=f"{base}#gen-ai-observability/agent-core"),
    )


def _lob(ownership: AssetOwnership | None, config: ObserverConfig) -> str | None:
    return ownership.tags.get(config.lob_tag) if ownership else None


def _row(scope: ScopeRef, insight: EnterpriseInsights, lob: str | None, pending: int, config: ObserverConfig) -> PlatformRow:
    attention = [item for item in insight.attention.items if item.category in HEALTH_CATEGORIES]
    health_observations = len(insight.runtime_infrastructure) + sum(len(item.health) for item in insight.consumer_operations)
    severities = {item.severity for item in attention}
    health = ("critical" if "critical" in severities else "warning" if "warning" in severities
              else "ok" if health_observations else "unknown")
    metrics = [metric for item in insight.consumer_operations for metric in item.metrics if metric.status == "fresh"]
    requests = sum((metric.value for metric in metrics if metric.metric == "requests"), Decimal(0))
    errors = sum((metric.value for metric in metrics if metric.metric == "errors"), Decimal(0))
    traces = tuple(dict.fromkeys(item.trace_ref for item in insight.finops.items if item.trace_ref))
    links = []
    if config.region is not None:
        links.append(NativeLink(kind="metrics", label="CloudWatch dashboard",
            url=f"{console_base(config.region, config)}#dashboards/dashboard/{dashboard_name(config, lob, scope.safe_ref)}"))
        links.extend(link for link in (trace_link(config, trace) for trace in traces[:5]) if link)
    return PlatformRow(
        application_ref=scope.safe_ref, display_name=scope.display_name, lob=lob, health=health,
        alarms=sum(1 for item in insight.attention.items if item.severity in {"critical", "warning"}),
        cost=tuple(CostCell(kind=item.kind, currency=item.currency, amount=item.amount, status=item.status)
                   for item in insight.finops.categories),
        cost_as_of=max((item.observed_at for item in insight.finops.items), default=None),
        error_rate=(errors / requests) if requests else None,
        quality_status="observed" if requests else "unknown",
        pending_reviews=pending, trace_refs=traces, links=tuple(links))


def platform_view(applications: Iterable[ScopeRef], insight_for: Callable[[str], EnterpriseInsights | None],
                  ownership: Mapping[str, AssetOwnership], pending_reviews: Callable[[str], int],
                  config: ObserverConfig, *, lob: str | None = None, use_case: str | None = None) -> PlatformView:
    """One row per permitted use case. ``insight_for`` returns None for an unpermitted scope: it is not counted."""
    scopes = sorted(applications, key=lambda scope: scope.safe_ref)
    lobs = sorted({value for scope in scopes if (value := _lob(ownership.get(scope.safe_ref), config))})
    rows, truncated = [], False
    for scope in scopes:
        row_lob = _lob(ownership.get(scope.safe_ref), config)
        if (use_case and scope.safe_ref != use_case) or (lob and row_lob != lob):
            continue
        if len(rows) == config.max_rows:
            truncated = True
            break
        insight = insight_for(scope.safe_ref)
        if insight is not None:
            rows.append(_row(scope, insight, row_lob, pending_reviews(scope.safe_ref), config))
    return PlatformView(observed_at=utc_now(), rows=tuple(rows), lobs=tuple(lobs), truncated=truncated,
        links=platform_links(config),
        links_reason=None if config.region else "No AWS Region is configured, so native console links are unavailable.")


def telemetry_views(rows: Iterable[PlatformRow], ownership: Mapping[str, AssetOwnership],
                    config: ObserverConfig) -> TelemetryViewsPlan:
    """The Executor's views: one CloudWatch dashboard per LoB and per use case, plus planned log subscriptions."""
    if config.region is None:
        raise HTTPException(503, "An AWS Region is required to plan CloudWatch dashboards.")
    rows = sorted(rows, key=lambda row: row.application_ref)

    def widget(title: str, terms: list[str]) -> dict:
        search = " OR ".join(f'"{term}"' for term in terms)
        return {"type": "metric", "width": 24, "height": 6, "properties": {
            "title": title, "region": config.region, "view": "timeSeries", "stat": "Sum", "period": 300,
            "metrics": [[{"expression": f"SEARCH('{{{config.metric_namespace}}} {search}', 'Sum', 300)",
                          "id": "e1", "label": title}]]}}

    dashboards, by_lob = [], {}
    for row in rows:
        by_lob.setdefault(row.lob, []).append(row)
        term = row.application_ref.removeprefix("application:")
        dashboards.append(DashboardPlan(name=dashboard_name(config, row.lob, row.application_ref), lob=row.lob,
            application_ref=row.application_ref, body={"widgets": [widget(row.display_name, [term])]}))
    for lob, members in sorted(by_lob.items(), key=lambda item: item[0] or ""):
        dashboards.append(DashboardPlan(name=dashboard_name(config, lob), lob=lob, body={"widgets": [
            widget(f"{lob or 'Unassigned'}: {row.display_name}", [row.application_ref.removeprefix("application:")])
            for row in members]}))
    subscriptions = tuple(
        SubscriptionPlan(application_ref=row.application_ref, log_group_prefix=prefix,
                         filter_name=dashboard_name(config, row.lob, row.application_ref))
        for row in rows
        if (owner := ownership.get(row.application_ref)) and (prefix := owner.tags.get(config.log_group_tag)))
    content = {"dashboards": [item.model_dump(mode="json") for item in dashboards],
               "subscriptions": [item.model_dump(mode="json") for item in subscriptions]}
    return TelemetryViewsPlan(digest=_digest(content), dashboards=tuple(dashboards), subscriptions=subscriptions)


def reviewer_pools() -> dict[str, frozenset[str]]:
    """Per-use-case reviewer pools: scope ref to group names or ``subject:<key>`` members."""
    from aigp_console_api.auth import _json_mapping

    pools = _json_mapping("AIGP_CONSOLE_REVIEWER_POOLS")
    if not all(isinstance(members, list) and all(isinstance(member, str) and member for member in members)
               for members in pools.values()):
        raise RuntimeError("AIGP_CONSOLE_REVIEWER_POOLS must map scope refs to lists of members")
    return {str(scope): frozenset(members) for scope, members in pools.items()}


def in_reviewer_pool(principal, scope_ref: str) -> bool:
    """Race fix L2: fail closed; a use case without a pool has no reviewers."""
    members = reviewer_pools().get(scope_ref, frozenset())
    identity = principal.identity
    return f"subject:{identity.subject_key}" in members or any(role in members for role in identity.roles)


def require_reviewer(principal, scope_ref: str) -> None:
    """Refuse (403) a principal outside the use case's reviewer pool."""
    if not in_reviewer_pool(principal, scope_ref):
        raise HTTPException(403, {"code": "reviewer_pool_denied",
                                  "message": "You are not in this use case's reviewer pool."})


def raise_finding(state, request: FindingRequest, *, actor: str, authorization: str, dispatcher, key: str) -> Finding:
    """Store a finding as a Console record, carrying the EventBridge event that announced it."""
    digest = _digest({"request": request.model_dump(mode="json"), "actor": actor})
    existing = state.idempotency.get(key)
    if existing:
        if existing.operation != "observer.finding" or existing.request_digest != digest:
            raise HTTPException(409, "Idempotency key belongs to another request.")
        return state.findings[existing.result_ref]
    if dispatcher is None:
        raise HTTPException(503, "An event bus is required to raise a finding.")
    ref = f"observer-finding:{uuid4()}"
    event_ref = dispatcher.dispatch(operation=FINDING_EVENT, detail={
        "finding_ref": ref, "application_ref": request.application_ref, "severity": request.severity,
        "trace_ref": request.trace_ref, "resource_ref": request.resource_ref})
    stamp = utc_now()
    finding = Finding(finding_ref=ref, actor_ref=actor, authorization_decision_ref=authorization,
                      event_ref=event_ref, raised_at=stamp, **request.model_dump())
    commit_records(state, (("findings", ref, finding, None),
        ("idempotency", key, IdempotencyRecord(idempotency_key=key, operation="observer.finding",
                                               request_digest=digest, result_ref=ref, created_at=stamp), None)))
    return finding


def seeded_review_task(scope_ref: str, *, now: datetime | None = None, ttl: timedelta = timedelta(hours=8)) -> ReviewProjection:
    """The one human-review task X-8's loop fixture seeds in demo (F7); prod raises it from X-9's onboarding agent."""
    stamp = now or utc_now()
    return ReviewProjection(review_ref=f"human:observer-seed:{scope_ref.removeprefix('application:')}",
        scope_ref=scope_ref, state="pending", task_type="observer-seeded-review", created_at=stamp,
        expires_at=stamp + ttl, payload_ref=f"payload:observer-seed:{scope_ref}")


__all__ = [
    "FINDING_EVENT", "ObserverConfig", "console_base", "dashboard_name", "in_reviewer_pool", "platform_links", "platform_view",
    "raise_finding", "require_reviewer", "reviewer_pools", "seeded_review_task", "telemetry_views",
    "trace_link", "xray_trace_id",
]
