"""Trace, log, and baggage correlation helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from opentelemetry import baggage, context, trace

from agentic_harness.shared.observability.instrumentation.models import CorrelationContext
from agentic_harness.shared.observability.integrations.opentelemetry.propagation import (
    TrustedBaggagePolicy,
    inject_trusted_context_headers,
)

_correlation_context: ContextVar[CorrelationContext | None] = ContextVar(
    "agentic_observability_correlation",
    default=None,
)


def current_correlation() -> CorrelationContext | None:
    """Return the correlation context active in this task/thread."""

    return _correlation_context.get()


def trace_log_correlation() -> dict[str, str | bool]:
    """Return identifiers suitable for structured log fields."""

    fields: dict[str, str | bool] = {}
    span_context = trace.get_current_span().get_span_context()
    if span_context.is_valid:
        fields.update(
            {
                "otel_trace_id": format(span_context.trace_id, "032x"),
                "otel_span_id": format(span_context.span_id, "016x"),
                "otel_trace_sampled": span_context.trace_flags.sampled,
            }
        )
    correlation = current_correlation()
    if correlation is not None:
        fields.update(
            {key.replace(".", "_"): value for key, value in correlation.as_attributes().items()}
        )
    return fields


def inject_context_headers(
    headers: dict[str, str] | None = None,
    *,
    policy: TrustedBaggagePolicy | None = None,
) -> dict[str, str]:
    """Inject active W3C trace context and allowlisted baggage.

    This compatibility helper now uses the trusted propagation policy. It does
    not forward arbitrary OpenTelemetry baggage or ``X-Amzn-Trace-Id``.
    """

    return inject_trusted_context_headers(headers, policy=policy)


@contextmanager
def correlation_scope(correlation: CorrelationContext) -> Iterator[CorrelationContext]:
    """Attach bounded correlation baggage for the duration of a scope."""

    otel_context = context.get_current()
    for key, value in correlation.as_baggage().items():
        otel_context = baggage.set_baggage(key, value, context=otel_context)
    otel_token = context.attach(otel_context)
    local_token: Token[CorrelationContext | None] = _correlation_context.set(correlation)
    try:
        yield correlation
    finally:
        _correlation_context.reset(local_token)
        context.detach(otel_token)
