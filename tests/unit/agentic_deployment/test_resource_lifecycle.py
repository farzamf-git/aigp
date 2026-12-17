"""Tests for normalized asynchronous resource lifecycle barriers."""

from __future__ import annotations

import pytest

from agentic_harness_delivery.deployment import (
    ResourceLifecycleEngine,
    ResourceLifecyclePolicy,
    ResourceLifecycleState,
    ResourceObservation,
    StepError,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class _Port:
    def __init__(self, observations: list[ResourceObservation]) -> None:
        self.observations = observations
        self.created = 0
        self.deleted = 0

    def create(self) -> tuple[str, ...]:
        self.created += 1
        return ("create-request",)

    def observe(self) -> ResourceObservation:
        if len(self.observations) > 1:
            return self.observations.pop(0)
        return self.observations[0]

    def delete(self) -> tuple[str, ...]:
        self.deleted += 1
        return ("delete-request",)


def _engine(port: _Port, clock: _Clock) -> ResourceLifecycleEngine:
    return ResourceLifecycleEngine(
        "test resource",
        port,
        policy=ResourceLifecyclePolicy(
            timeout_seconds=5,
            initial_poll_seconds=1,
            maximum_poll_seconds=1,
        ),
        clock=clock,
        sleeper=clock.sleep,
    )


def test_create_stabilizes_from_absent_to_ready() -> None:
    clock = _Clock()
    port = _Port(
        [
            ResourceObservation(ResourceLifecycleState.ABSENT),
            ResourceObservation(ResourceLifecycleState.CREATING),
            ResourceObservation(
                ResourceLifecycleState.READY,
                provider_request_ids=("ready-request",),
            ),
        ]
    )

    result = _engine(port, clock).create_and_stabilize()

    assert port.created == 1
    assert result.final_state is ResourceLifecycleState.READY
    assert result.provider_request_ids == ("create-request", "ready-request")
    assert result.poll_attempts == 3


def test_delete_is_idempotent_and_verifies_absence() -> None:
    clock = _Clock()
    port = _Port(
        [
            ResourceObservation(ResourceLifecycleState.DELETING),
            ResourceObservation(ResourceLifecycleState.ABSENT),
        ]
    )

    result = _engine(port, clock).delete_and_verify_absent()

    assert port.deleted == 1
    assert result.final_state is ResourceLifecycleState.ABSENT
    assert result.provider_request_ids == ("delete-request",)
    assert result.poll_attempts == 2


def test_use_requires_ready_and_failed_stabilization_fails_closed() -> None:
    clock = _Clock()
    ready = _Port([ResourceObservation(ResourceLifecycleState.READY)])
    assert _engine(ready, clock).use(lambda: "used") == "used"

    failed = _Port(
        [
            ResourceObservation(ResourceLifecycleState.ABSENT),
            ResourceObservation(ResourceLifecycleState.FAILED, detail="provider error"),
        ]
    )
    with pytest.raises(StepError, match="failed state"):
        _engine(failed, _Clock()).create_and_stabilize()
