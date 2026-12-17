"""Tests for deterministic provider-neutral lifecycle replay."""

from dataclasses import replace

import pytest

from agentic_harness_testing.replay.engine import FakeClock, LifecycleReplayEngine
from agentic_harness_testing.replay.fixtures import load_fixture
from agentic_harness_testing.replay.models import (
    LifecycleObservation,
    LifecycleOperation,
    LifecycleReplayFixture,
    ObservationDisposition,
    OutcomeClassification,
    ReplayTermination,
)


def _fixture(
    operation: LifecycleOperation,
    *observations: LifecycleObservation,
    timeout_seconds: float = 10,
) -> LifecycleReplayFixture:
    return LifecycleReplayFixture(
        fixture_id=f"{operation.value}-fixture",
        resource_kind="generic-resource",
        operation=operation,
        timeout_seconds=timeout_seconds,
        observations=observations,
    )


def _observation(
    at_seconds: float,
    state: str,
    disposition: ObservationDisposition,
    *,
    reason_code: str | None = None,
) -> LifecycleObservation:
    return LifecycleObservation(
        at_seconds=at_seconds,
        state=state,
        disposition=disposition,
        reason_code=reason_code,
    )


@pytest.mark.parametrize("operation", [LifecycleOperation.CREATE, LifecycleOperation.UPDATE])
def test_create_and_update_progress_to_ready(operation: LifecycleOperation) -> None:
    fixture = _fixture(
        operation,
        _observation(0, "CREATING", ObservationDisposition.IN_PROGRESS),
        _observation(2, "READY", ObservationDisposition.READY),
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.succeeded is True
    assert report.retryable is False
    assert report.classification is OutcomeClassification.SUCCESS
    assert report.termination is ReplayTermination.TARGET_REACHED
    assert report.elapsed_seconds == 2
    assert [item.classification for item in report.observations] == [
        OutcomeClassification.RETRYABLE,
        OutcomeClassification.SUCCESS,
    ]
    assert report.verify(fixture)


def test_update_can_observe_creating_before_ready() -> None:
    fixture = _fixture(
        LifecycleOperation.UPDATE,
        _observation(0, "UPDATING", ObservationDisposition.IN_PROGRESS),
        _observation(1, "CREATING", ObservationDisposition.IN_PROGRESS),
        _observation(3, "READY", ObservationDisposition.READY),
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.succeeded
    assert tuple(item.state for item in report.observations) == (
        "UPDATING",
        "CREATING",
        "READY",
    )


def test_failed_state_is_deterministic_and_stops_replay() -> None:
    fixture = _fixture(
        LifecycleOperation.CREATE,
        _observation(0, "CREATING", ObservationDisposition.IN_PROGRESS),
        _observation(
            1,
            "FAILED",
            ObservationDisposition.FAILED,
            reason_code="invalid-contract",
        ),
        _observation(2, "READY", ObservationDisposition.READY),
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.succeeded is False
    assert report.retryable is False
    assert report.classification is OutcomeClassification.DETERMINISTIC
    assert report.termination is ReplayTermination.TERMINAL_FAILURE
    assert tuple(item.state for item in report.observations) == ("CREATING", "FAILED")
    assert report.elapsed_seconds == 1


def test_unfinished_sequence_times_out_using_fake_clock_without_sleeping() -> None:
    clock = FakeClock(current=20)
    fixture = _fixture(
        LifecycleOperation.CREATE,
        _observation(0, "CREATING", ObservationDisposition.IN_PROGRESS),
        _observation(4, "CREATING", ObservationDisposition.IN_PROGRESS),
        timeout_seconds=5,
    )

    report = LifecycleReplayEngine(clock=clock).replay(fixture)

    assert clock.current == 25
    assert report.classification is OutcomeClassification.RETRYABLE
    assert report.termination is ReplayTermination.TIMEOUT
    assert report.elapsed_seconds == 5
    assert report.retryable is True


def test_observation_beyond_deadline_is_not_consumed() -> None:
    fixture = _fixture(
        LifecycleOperation.UPDATE,
        _observation(1, "UPDATING", ObservationDisposition.IN_PROGRESS),
        _observation(6, "READY", ObservationDisposition.READY),
        timeout_seconds=5,
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.termination is ReplayTermination.TIMEOUT
    assert tuple(item.state for item in report.observations) == ("UPDATING",)
    assert report.elapsed_seconds == 5


def test_delete_progresses_to_absent() -> None:
    fixture = _fixture(
        LifecycleOperation.DELETE,
        _observation(0, "DELETING", ObservationDisposition.IN_PROGRESS),
        _observation(2, "ABSENT", ObservationDisposition.ABSENT),
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.succeeded
    assert report.termination is ReplayTermination.TARGET_REACHED
    assert report.elapsed_seconds == 2


def test_delete_not_found_is_idempotent_success() -> None:
    fixture = _fixture(
        LifecycleOperation.DELETE,
        _observation(
            0,
            "NOT_FOUND",
            ObservationDisposition.ABSENT,
            reason_code="not-found",
        ),
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.succeeded
    assert report.elapsed_seconds == 0
    assert report.observations[0].reason_code == "not-found"


def test_dependency_blocked_observation_is_retryable_before_success() -> None:
    fixture = _fixture(
        LifecycleOperation.DELETE,
        _observation(
            0,
            "DEPENDENCY_BLOCKED",
            ObservationDisposition.DEPENDENCY_BLOCKED,
            reason_code="dependent-resource",
        ),
        _observation(3, "ABSENT", ObservationDisposition.ABSENT),
    )

    report = LifecycleReplayEngine().replay(fixture)

    assert report.succeeded
    assert report.observations[0].classification is OutcomeClassification.RETRYABLE
    assert report.observations[1].classification is OutcomeClassification.SUCCESS


def test_fixture_loader_accepts_only_sanitized_in_memory_shapes() -> None:
    fixture = load_fixture(
        {
            "fixture_id": "create-ready",
            "resource_kind": "generic-resource",
            "operation": "create",
            "timeout_seconds": 5,
            "observations": [
                {
                    "at_seconds": 0,
                    "state": "READY",
                    "disposition": "ready",
                    "reason_code": None,
                }
            ],
        }
    )

    assert fixture.operation is LifecycleOperation.CREATE
    assert fixture.observations[0].disposition is ObservationDisposition.READY
    assert load_fixture(fixture) is fixture


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {
                "fixture_id": "unsafe",
                "resource_kind": "generic-resource",
                "operation": "create",
                "timeout_seconds": 5,
                "observations": [],
                "provider_response": {"secret": "must-not-be-stored"},
            },
            "unsupported fields",
        ),
        (
            {
                "fixture_id": "unsafe",
                "resource_kind": "generic-resource",
                "operation": "create",
                "timeout_seconds": 5,
                "observations": [
                    {
                        "at_seconds": 0,
                        "state": "READY",
                        "disposition": "ready",
                        "raw_message": "credential material",
                    }
                ],
            },
            "unsupported fields",
        ),
    ],
)
def test_fixture_loader_rejects_provider_payload_escape_hatches(
    payload: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        load_fixture(payload)


def test_fixture_requires_ordered_observations_and_safe_labels() -> None:
    with pytest.raises(ValueError, match="ordered"):
        _fixture(
            LifecycleOperation.CREATE,
            _observation(2, "CREATING", ObservationDisposition.IN_PROGRESS),
            _observation(1, "READY", ObservationDisposition.READY),
        )

    with pytest.raises(ValueError, match="uppercase"):
        _observation(0, "ready with details", ObservationDisposition.READY)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_fixture_and_clock_reject_non_finite_time_values(value: float) -> None:
    with pytest.raises(ValueError, match="offset"):
        _observation(value, "READY", ObservationDisposition.READY)

    with pytest.raises(ValueError, match="positive"):
        _fixture(
            LifecycleOperation.CREATE,
            _observation(0, "READY", ObservationDisposition.READY),
            timeout_seconds=value,
        )

    with pytest.raises(ValueError, match="zero"):
        FakeClock(current=value)


def test_report_digest_is_stable_bound_to_fixture_and_detects_tampering() -> None:
    fixture = _fixture(
        LifecycleOperation.CREATE,
        _observation(0, "CREATING", ObservationDisposition.IN_PROGRESS),
        _observation(2, "READY", ObservationDisposition.READY),
    )

    first = LifecycleReplayEngine().replay(fixture)
    second = LifecycleReplayEngine().replay(fixture)
    changed_fixture = replace(fixture, timeout_seconds=11)
    tampered = replace(first, elapsed_seconds=3)

    assert first.report_digest == second.report_digest
    assert first.fixture_digest == fixture.digest
    assert first.verify(changed_fixture) is False
    assert tampered.verify(fixture) is False
