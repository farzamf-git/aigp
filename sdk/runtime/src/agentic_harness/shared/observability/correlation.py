"""Compatibility facade for correlation context."""

from agentic_harness.shared.observability.context.correlation import (
    correlation_scope,
    current_correlation,
    inject_context_headers,
    trace_log_correlation,
)

__all__ = [
    "correlation_scope",
    "current_correlation",
    "inject_context_headers",
    "trace_log_correlation",
]
