"""Stable propagation API backed by the OpenTelemetry context integration."""

from agentic_harness.shared.observability.integrations.opentelemetry.propagation import (
    PropagationBoundary,
    SanitizedPropagation,
    TrustedBaggagePolicy,
    extract_trusted_context,
    format_baggage,
    inject_trusted_context_headers,
    normalize_headers,
    parse_baggage,
    sanitize_inbound_headers,
    trusted_inbound_context,
)

__all__ = [
    "PropagationBoundary",
    "SanitizedPropagation",
    "TrustedBaggagePolicy",
    "extract_trusted_context",
    "format_baggage",
    "inject_trusted_context_headers",
    "normalize_headers",
    "parse_baggage",
    "sanitize_inbound_headers",
    "trusted_inbound_context",
]
