"""Platform observability view, native links, findings and Executor telemetry views (plan WP OBS-1)."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import AwareDatetime, Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference

LinkKind = Literal["logs-insights", "metrics", "xray-traces", "xray-trace", "agentcore-observability", "agentcore-session"]


class NativeLink(ImmutableSchema):
    """A click-through to the native AWS console; the browser never calls AWS itself."""
    kind: LinkKind
    label: str
    url: str


# A cost figure; amount is None when unknown.
class CostCell(ImmutableSchema):
    kind: str
    currency: str | None = None
    amount: Decimal | None = None
    status: Literal["observed", "stale", "unavailable", "not-additive"]


# One use case's row of the platform view.
class PlatformRow(ImmutableSchema):
    application_ref: Reference
    display_name: str
    lob: str | None = None
    # Unknown stays unknown: no observation is never shown as healthy.
    health: Literal["ok", "warning", "critical", "unknown"]
    alarms: int = Field(ge=0)
    cost: tuple[CostCell, ...] = ()
    # G-10: every cost view says when its newest ledger observation was taken.
    cost_as_of: AwareDatetime | None = None
    error_rate: Decimal | None = Field(default=None, ge=0)
    quality_status: Literal["observed", "unknown"]
    pending_reviews: int = Field(ge=0)
    trace_refs: tuple[str, ...] = ()
    links: tuple[NativeLink, ...] = ()


# The platform view across use cases.
class PlatformView(ImmutableSchema):
    schema_version: Literal["aigp.observer-platform.v1"] = "aigp.observer-platform.v1"
    observed_at: AwareDatetime
    rows: tuple[PlatformRow, ...]
    lobs: tuple[str, ...]
    truncated: bool = False
    links: tuple[NativeLink, ...] = ()
    links_reason: str | None = None


# Raise a finding on a use case.
class FindingRequest(ImmutableSchema):
    application_ref: Reference
    severity: Literal["critical", "warning", "info"]
    summary: str = Field(min_length=1, max_length=500)
    trace_ref: Reference | None = None
    resource_ref: Reference | None = None


# A raised finding.
class Finding(ImmutableSchema):
    finding_ref: Reference
    application_ref: Reference
    severity: Literal["critical", "warning", "info"]
    summary: str
    trace_ref: Reference | None = None
    resource_ref: Reference | None = None
    actor_ref: Reference
    authorization_decision_ref: Reference
    event_ref: Reference
    raised_at: AwareDatetime


# A CloudWatch dashboard to create.
class DashboardPlan(ImmutableSchema):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,255}$")
    lob: str | None = None
    application_ref: Reference | None = None
    body: dict[str, Any]


# A log subscription filter to create.
class SubscriptionPlan(ImmutableSchema):
    application_ref: Reference
    log_group_prefix: str
    filter_name: str


# Dashboards and subscriptions to create, bound to a digest.
class TelemetryViewsPlan(ImmutableSchema):
    digest: str
    dashboards: tuple[DashboardPlan, ...]
    subscriptions: tuple[SubscriptionPlan, ...]
    subscription_status: Literal["planned-only"] = "planned-only"
    subscription_reason: str = "Log-group subscriptions apply only through an approved telemetry sink."


# Apply the plan with the digest the caller reviewed.
class TelemetryViewsApply(ImmutableSchema):
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


# The dashboards created and their links.
class TelemetryViewsResult(ImmutableSchema):
    digest: str
    dashboards: tuple[str, ...]
    links: tuple[NativeLink, ...] = ()


class ConversationHop(ImmutableSchema):
    """One event of a conversation: a span, a Runtime log line, an interceptor join line, a model invocation, a vended
    AgentCore log line or a use case's tool log line."""
    timestamp: str
    source: Literal["span", "runtime", "interceptor", "invocation", "vended", "tool", "other"]
    log_group: str
    trace_id: str | None = None
    name: str | None = None
    cost_usd: Decimal | None = None  # the interceptor join line (event "aigp.call") only
    event: dict[str, Any]


class ConversationView(ImmutableSchema):
    """DR16: every event on the traces of one session, in time order, with the join lines' cost."""
    session_id: str
    trace_ids: tuple[str, ...]
    hops: tuple[ConversationHop, ...]
    cost_usd: Decimal | None = None  # None when no join line carries a cost


class PlatformLogEvent(ImmutableSchema):
    """One allowlisted platform event (span, Runtime, interceptor, invocation, vended or tool line): identifiers, names,
    status codes and timings only. No message, attributes, prompt, payload or user and client identity."""
    timestamp: str
    source: Literal["span", "runtime", "interceptor", "invocation", "vended", "tool", "other"]
    log_group: str
    trace_id: str | None = None
    span_id: str | None = None
    name: str | None = None
    status: str | None = None
    outcome: str | None = None
    request_id: str | None = None
    duration_ms: float | None = None
    cost_usd: Decimal | None = None


class PlatformLogPage(ImmutableSchema):
    """Platform-wide logs and traces across use cases in one time window, one page of traces (newest first)."""
    start: AwareDatetime
    end: AwareDatetime
    use_case: str | None = None
    trace_ids: tuple[str, ...]
    events: tuple[PlatformLogEvent, ...]
    next_cursor: str | None = None
    truncated: bool = False  # step 1 hit its trace bound; narrow the window


__all__ = [
    "ConversationHop", "ConversationView", "CostCell", "DashboardPlan", "Finding", "FindingRequest", "NativeLink", "PlatformLogEvent", "PlatformLogPage", "PlatformRow",
    "PlatformView",
    "SubscriptionPlan", "TelemetryViewsApply", "TelemetryViewsPlan", "TelemetryViewsResult",
]
