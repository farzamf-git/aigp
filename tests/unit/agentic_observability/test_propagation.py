"""Trusted propagation boundary tests."""

from __future__ import annotations

import pytest
from opentelemetry import baggage, context
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    PropagationBoundary,
    TrustedBaggagePolicy,
    extract_trusted_context,
    format_baggage,
    inject_trusted_context_headers,
    normalize_headers,
    parse_baggage,
    sanitize_inbound_headers,
    trusted_inbound_context,
)


def test_external_boundary_preserves_w3c_trace_but_drops_caller_baggage() -> None:
    result = sanitize_inbound_headers(
        {
            "traceparent": "00-" + ("1" * 32) + "-" + ("2" * 16) + "-01",
            "tracestate": "vendor=value",
            "baggage": "agentic.journey_id=jrn_untrusted,principal_ref=admin",
            "X-Amzn-Trace-Id": "Root=1-untrusted",
            "Authorization": "Bearer secret",
        }
    )

    assert set(result.carrier) == {"traceparent", "tracestate"}
    assert result.accepted_baggage == {}
    assert "agentic.journey_id" in result.dropped_baggage_keys
    assert "x-amzn-trace-id" not in result.carrier
    assert "authorization" not in result.carrier


def test_trusted_internal_boundary_accepts_only_allowlisted_bounded_baggage() -> None:
    result = sanitize_inbound_headers(
        {
            "baggage": (
                "agentic.journey_id=jrn_123,"
                "agentic.continuation_ref=checkpoint_4,"
                "principal_ref=principal-secret"
            )
        },
        boundary=PropagationBoundary.TRUSTED_INTERNAL,
    )

    assert result.accepted_baggage == {
        "agentic.continuation_ref": "checkpoint_4",
        "agentic.journey_id": "jrn_123",
    }
    assert result.dropped_baggage_keys == ("principal_ref",)
    extracted = extract_trusted_context(
        result.carrier,
        boundary=PropagationBoundary.TRUSTED_INTERNAL,
    )
    assert baggage.get_baggage("agentic.journey_id", context=extracted) == "jrn_123"
    assert baggage.get_baggage("principal_ref", context=extracted) is None


def test_outbound_injection_filters_ambient_baggage_and_preserves_headers() -> None:
    propagation_context = context.get_current()
    propagation_context = baggage.set_baggage(
        "agentic.journey_id",
        "jrn_safe",
        context=propagation_context,
    )
    propagation_context = baggage.set_baggage(
        "authorization",
        "Bearer secret",
        context=propagation_context,
    )

    headers = inject_trusted_context_headers(
        {"content-type": "application/json", "X-Amzn-Trace-Id": "remove"},
        propagation_context=propagation_context,
    )

    assert headers["content-type"] == "application/json"
    assert "agentic.journey_id=jrn_safe" in headers["baggage"]
    assert "authorization" not in headers["baggage"]
    assert "X-Amzn-Trace-Id" not in headers


def test_trusted_inbound_scope_restores_previous_context() -> None:
    previous = baggage.set_baggage("agentic.journey_id", "outer")
    token = context.attach(previous)
    try:
        with trusted_inbound_context(
            {"baggage": "agentic.journey_id=inner"},
            boundary=PropagationBoundary.TRUSTED_INTERNAL,
        ):
            assert baggage.get_baggage("agentic.journey_id") == "inner"
        assert baggage.get_baggage("agentic.journey_id") == "outer"
    finally:
        context.detach(token)


def test_baggage_policy_rejects_identity_and_security_keys() -> None:
    with pytest.raises(ValidationError, match="identity/security"):
        TrustedBaggagePolicy(allowed_keys=frozenset({"principal_ref"}))


def test_public_propagation_helpers_round_trip_baggage() -> None:
    encoded = format_baggage({"agentic.journey_id": "jrn 1"})

    assert encoded == "agentic.journey_id=jrn%201"
    assert parse_baggage(encoded) == {"agentic.journey_id": "jrn 1"}
    assert normalize_headers({"TraceParent": "parent"}) == {"traceparent": "parent"}


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("00-" + "1" * 32 + "-" + "2" * 16 + "-01", True),
        ("00-" + "0" * 32 + "-" + "2" * 16 + "-01", False),
        ("00-" + "1" * 32 + "-" + "0" * 16 + "-01", False),
        ("00-" + "A" * 32 + "-" + "2" * 16 + "-01", False),
        ("ff-" + "1" * 32 + "-" + "2" * 16 + "-01", False),
        ("00-" + "1" * 32 + "-" + "2" * 16 + "-01-extra", False),
        (None, False),
    ],
)
def test_strict_traceparent_drops_invalid_values(value: object, valid: bool) -> None:
    from agentic_harness.shared.observability.integrations.opentelemetry.propagation import (
        valid_traceparent,
    )

    assert valid_traceparent(value) == (value if valid else None)
    carrier = sanitize_inbound_headers({"traceparent": value} if value else {}).carrier
    assert ("traceparent" in carrier) is valid
