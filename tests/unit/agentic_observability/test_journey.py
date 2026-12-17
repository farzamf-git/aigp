"""Journey context and instrumentation integration tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentic_harness.shared.observability import (
    InMemoryTelemetryRecorder,
    JourneyContext,
    MetricDefinition,
    MetricKind,
    current_journey,
    instrumentation,
    journey_scope,
    new_journey_context,
)


def test_journey_scope_is_task_local_nested_and_restored() -> None:
    outer = JourneyContext(journey_id="jrn_outer", phase="ingress")
    inner = JourneyContext(journey_id="jrn_inner", phase="routing")

    assert current_journey() is None
    with journey_scope(outer):
        assert current_journey() == outer
        with journey_scope(inner):
            assert current_journey() == inner
        assert current_journey() == outer
    assert current_journey() is None


def test_new_journey_context_is_opaque_and_server_generated() -> None:
    first = new_journey_context(session_id="session-1", phase="submitted")
    second = new_journey_context()

    assert first.journey_id.startswith("jrn_")
    assert first.journey_id != second.journey_id
    assert "session-1" not in first.journey_id
    assert first.as_log_fields()["journey_phase"] == "submitted"


def test_journey_rejects_partial_or_invalid_predecessor() -> None:
    with pytest.raises(ValidationError, match="must be supplied together"):
        JourneyContext(
            journey_id="jrn_test",
            predecessor_trace_id="1" * 32,
        )
    with pytest.raises(ValidationError, match="must not be all zeros"):
        JourneyContext(
            journey_id="jrn_test",
            predecessor_trace_id="0" * 32,
            predecessor_span_id="1" * 16,
        )


def test_journey_enriches_spans_and_events_but_not_metrics() -> None:
    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.journey", recorder=recorder)
    metric = MetricDefinition(
        name="journey.operations",
        kind=MetricKind.COUNTER,
        allowed_dimensions=frozenset({"agentic.journey.id", "journey_phase"}),
    )
    journey = JourneyContext(
        journey_id="jrn_opaque",
        session_id="session-1",
        phase="routing",
        attempt=2,
    )

    with journey_scope(journey):
        with obs.span("route"):
            obs.event("routing.selected")
        obs.counter(
            metric,
            attributes={
                "agentic.journey.id": journey.journey_id,
                "journey_phase": journey.phase,
            },
        )

    span = recorder.by_kind("span")[0]
    event = recorder.by_kind("event")[0]
    counter = recorder.by_kind("counter")[0]
    assert span.attributes["agentic.journey.id"] == "jrn_opaque"
    assert span.attributes["session.id"] == "session-1"
    assert span.attributes["agentic.journey.phase"] == "routing"
    assert event.attributes["agentic.journey.id"] == "jrn_opaque"
    assert counter.attributes == {"journey_phase": "routing"}


def test_with_updates_revalidates_the_result() -> None:
    journey = JourneyContext(journey_id="jrn_test", attempt=1)

    assert journey.with_updates(phase="review", attempt=2).attempt == 2
    assert journey.with_updates(phase=None).phase is None
    with pytest.raises(ValidationError):
        journey.with_updates(attempt=0)
    with pytest.raises(ValidationError):
        journey.with_updates(unknown="value")
