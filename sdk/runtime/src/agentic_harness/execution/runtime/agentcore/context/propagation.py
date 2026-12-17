"""AgentCore request-context normalization over Observability propagation."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_harness.execution.runtime.agentcore.errors import RuntimeProtocolError
from agentic_harness.shared.contracts.execution import RuntimeRequestContext, TraceContext
from agentic_harness.shared.contracts.execution.ports import (
    ContextIdentityEvidenceResolver,
    ContextIdentityResolver,
    ContextJourneyResolver,
)
from agentic_harness.shared.observability.context.propagation import (
    format_baggage as _format_baggage,
)
from agentic_harness.shared.observability.context.propagation import (
    normalize_headers,
)
from agentic_harness.shared.observability.context.propagation import (
    parse_baggage as _parse_baggage,
)

_PROPAGATION_NAMES = {
    "x-amzn-trace-id": "trace_id",
    "traceparent": "trace_parent",
    "tracestate": "trace_state",
    "baggage": "baggage",
}
_JOURNEY_BAGGAGE_KEYS = (
    "agentic.journey_id",
    "agentic.run_id",
    "journey_id",
    "application_job_id",
)


def parse_baggage(value: str | None) -> dict[str, str]:
    """Adapt the Observability-owned W3C parser to AgentCore errors."""

    try:
        return _parse_baggage(value)
    except ValueError as exc:
        raise RuntimeProtocolError(str(exc)) from exc


def format_baggage(values: Mapping[str, str]) -> str | None:
    """Adapt the Observability-owned W3C formatter to AgentCore errors."""

    try:
        return _format_baggage(values)
    except ValueError as exc:
        raise RuntimeProtocolError(str(exc)) from exc


def journey_id_from_baggage(value: str | None) -> str | None:
    """Resolve the canonical journey reference from supported baggage aliases."""

    values = parse_baggage(value)
    return next((values[key] for key in _JOURNEY_BAGGAGE_KEYS if values.get(key)), None)


def trace_context_from_headers(headers: Mapping[str, Any] | None) -> TraceContext:
    """Extract AWS/W3C trace values from a case-insensitive carrier."""

    carrier = normalize_headers(headers)
    values = {field: carrier.get(header) for header, field in _PROPAGATION_NAMES.items()}
    return TraceContext(**values)


def merge_trace_context(explicit: TraceContext, injected: Mapping[str, Any] | None) -> TraceContext:
    """Fill absent explicit propagation fields from an injected carrier."""

    inherited = trace_context_from_headers(injected)
    return TraceContext(
        trace_id=explicit.trace_id or inherited.trace_id,
        trace_parent=explicit.trace_parent or inherited.trace_parent,
        trace_state=explicit.trace_state or inherited.trace_state,
        baggage=explicit.baggage or inherited.baggage,
    )


def normalize_request_context(
    context: Any = None,
    *,
    headers: Mapping[str, Any] | None = None,
    identity_resolver: ContextIdentityResolver | None = None,
    identity_evidence_resolver: ContextIdentityEvidenceResolver | None = None,
    journey_resolver: ContextJourneyResolver | None = None,
) -> RuntimeRequestContext:
    """Normalize an AgentCore ``RequestContext``, mapping, or test object.

    Identity is deliberately opaque. A host may inject an identity-module
    resolver, but this package does not authenticate or authorize callers.
    """

    context_headers: Mapping[str, Any] | None = None
    session_id: str | None = None
    request_id: str | None = None
    attributes: dict[str, Any] = {}
    if isinstance(context, Mapping):
        context_headers = context.get("request_headers") or context.get("headers")
        session_id = context.get("session_id") or context.get("runtime_session_id")
        request_id = context.get("request_id")
    elif context is not None:
        context_headers = getattr(context, "request_headers", None) or getattr(
            context, "headers", None
        )
        session_id = getattr(context, "session_id", None)
        request_id = getattr(context, "request_id", None)
        request = getattr(context, "request", None)
        if request_id is None and request is not None:
            request_id = getattr(getattr(request, "state", None), "request_id", None)
        if request is not None:
            attributes["request"] = request

    carrier = normalize_headers(context_headers)
    carrier.update(normalize_headers(headers))
    runtime_user_id = carrier.get("x-amzn-bedrock-agentcore-runtime-user-id")
    request_id = request_id or carrier.get("x-amzn-requestid") or carrier.get("x-amzn-request-id")
    identity = identity_resolver(carrier, context) if identity_resolver is not None else None
    identity_evidence = (
        identity_evidence_resolver(identity, carrier, context)
        if identity_evidence_resolver is not None
        else None
    )
    try:
        baggage = parse_baggage(carrier.get("baggage"))
    except RuntimeProtocolError:
        # Correlation is optional and never authoritative. Ignore malformed
        # third-party baggage rather than rejecting an otherwise valid request.
        baggage = {}
    journey_id = next(
        (baggage[key] for key in _JOURNEY_BAGGAGE_KEYS if baggage.get(key)),
        None,
    )
    # Once a canonical value is selected, expose the legacy model alias with
    # that same value rather than allowing stale duplicate baggage to split one
    # invocation into two apparent journeys.
    legacy_job_id = journey_id
    journey = (
        journey_resolver(journey_id, carrier, context) if journey_resolver is not None else None
    )
    return RuntimeRequestContext(
        session_id=session_id,
        runtime_user_id=runtime_user_id,
        request_id=request_id,
        headers=carrier,
        trace=trace_context_from_headers(carrier),
        journey_id=journey_id,
        application_job_id=legacy_job_id,
        journey=journey,
        identity=identity,
        identity_evidence=identity_evidence,
        attributes=attributes,
    )
