"""Provider-neutral continuation and span-link tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    JourneyContext,
    JourneyContinuation,
    SpanContextReference,
    SpanLink,
    SpanLinkRelationship,
)


def _span_context() -> SpanContextReference:
    return SpanContextReference(
        trace_id="1" * 32,
        span_id="2" * 16,
        trace_flags=1,
        remote=False,
    )


def test_span_context_is_plain_serializable_data() -> None:
    context = _span_context()
    restored = SpanContextReference.model_validate_json(context.model_dump_json())

    assert restored == context
    assert restored.as_log_fields() == {
        "trace_id": "1" * 32,
        "span_id": "2" * 16,
        "trace_flags": 1,
        "trace_remote": False,
    }


def test_span_context_rejects_invalid_ids() -> None:
    with pytest.raises(ValidationError):
        SpanContextReference(trace_id="1", span_id="2" * 16)
    with pytest.raises(ValidationError, match="must not be all zeros"):
        SpanContextReference(trace_id="0" * 32, span_id="2" * 16)


def test_continuation_round_trip_increments_attempt_and_links_predecessor() -> None:
    journey = JourneyContext(
        journey_id="jrn_test",
        session_id="session-1",
        application_ref="app-ref",
        phase="review",
        attempt=3,
    )
    continuation = JourneyContinuation.from_journey(
        journey,
        continuation_ref="continuation-1",
        predecessor=_span_context(),
    )

    serialized = continuation.model_dump_json()
    restored = JourneyContinuation.model_validate_json(serialized)
    resumed = restored.resume(phase="release")
    link = restored.span_link()

    assert resumed.journey_id == journey.journey_id
    assert resumed.attempt == 4
    assert resumed.phase == "release"
    assert resumed.predecessor_trace_id == "1" * 32
    assert resumed.predecessor_span_id == "2" * 16
    assert resumed.continuation_ref == "continuation-1"
    assert link == SpanLink(
        context=_span_context(),
        relationship=SpanLinkRelationship.CONTINUATION,
        attributes={"agentic.journey.id": "jrn_test"},
    )


def test_continuation_never_contains_identity_or_credentials() -> None:
    fields = set(JourneyContinuation.model_fields)

    assert fields.isdisjoint(
        {
            "principal",
            "principal_ref",
            "identity",
            "authority",
            "authority_ref",
            "token",
            "credential",
            "claims",
        }
    )


def test_span_links_reject_sensitive_attributes() -> None:
    with pytest.raises(ValidationError, match="sensitive"):
        SpanLink(
            context=_span_context(),
            attributes={"authorization": "Bearer secret"},
        )
