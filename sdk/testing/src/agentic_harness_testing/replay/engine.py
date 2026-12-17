"""Deterministic lifecycle replay without provider calls or wall-clock sleeping."""

from __future__ import annotations

import math
from dataclasses import dataclass

from agentic_harness_testing.replay.fixtures import load_fixture
from agentic_harness_testing.replay.models import (
    LifecycleObservation,
    LifecycleOperation,
    LifecycleReplayFixture,
    LifecycleReplayReport,
    ObservationDisposition,
    OutcomeClassification,
    ReplayedObservation,
    ReplayTermination,
)


@dataclass(slots=True)
class FakeClock:
    """Monotonic clock advanced explicitly by replay observations."""

    current: float = 0.0

    def __post_init__(self) -> None:
        normalized_current = float(self.current)
        if not math.isfinite(normalized_current) or normalized_current < 0:
            raise ValueError("fake clock cannot start before zero")
        self.current = normalized_current

    def __call__(self) -> float:
        return self.current

    def advance_to(self, target: float) -> None:
        """Advance monotonically without sleeping."""

        normalized_target = float(target)
        if not math.isfinite(normalized_target) or normalized_target < self.current:
            raise ValueError("fake clock cannot move backwards")
        self.current = normalized_target


class LifecycleReplayEngine:
    """Evaluate normalized lifecycle observations against operation semantics."""

    def __init__(self, *, clock: FakeClock | None = None) -> None:
        self._clock = clock or FakeClock()

    def replay(
        self,
        fixture: LifecycleReplayFixture | dict[str, object],
    ) -> LifecycleReplayReport:
        """Replay a sanitized sequence and return digest-bound evidence."""

        loaded = load_fixture(fixture)
        started_at = self._clock()
        deadline = started_at + loaded.timeout_seconds
        evaluated: list[ReplayedObservation] = []

        for sequence, observation in enumerate(loaded.observations, start=1):
            observation_time = started_at + observation.at_seconds
            if observation_time > deadline:
                self._clock.advance_to(deadline)
                return self._report_timeout(loaded, started_at, evaluated)

            self._clock.advance_to(observation_time)
            classification = _classify_observation(loaded.operation, observation)
            evaluated.append(
                ReplayedObservation(
                    sequence=sequence,
                    at_seconds=observation.at_seconds,
                    state=observation.state,
                    disposition=observation.disposition,
                    classification=classification,
                    reason_code=observation.reason_code,
                )
            )
            if classification is OutcomeClassification.SUCCESS:
                return LifecycleReplayReport.create(
                    fixture=loaded,
                    classification=classification,
                    termination=ReplayTermination.TARGET_REACHED,
                    elapsed_seconds=self._clock() - started_at,
                    observations=tuple(evaluated),
                )
            if classification is OutcomeClassification.DETERMINISTIC:
                return LifecycleReplayReport.create(
                    fixture=loaded,
                    classification=classification,
                    termination=ReplayTermination.TERMINAL_FAILURE,
                    elapsed_seconds=self._clock() - started_at,
                    observations=tuple(evaluated),
                )

        self._clock.advance_to(deadline)
        return self._report_timeout(loaded, started_at, evaluated)

    def _report_timeout(
        self,
        fixture: LifecycleReplayFixture,
        started_at: float,
        evaluated: list[ReplayedObservation],
    ) -> LifecycleReplayReport:
        return LifecycleReplayReport.create(
            fixture=fixture,
            classification=OutcomeClassification.RETRYABLE,
            termination=ReplayTermination.TIMEOUT,
            elapsed_seconds=self._clock() - started_at,
            observations=tuple(evaluated),
        )


def _classify_observation(
    operation: LifecycleOperation,
    observation: LifecycleObservation,
) -> OutcomeClassification:
    if observation.disposition is ObservationDisposition.FAILED:
        return OutcomeClassification.DETERMINISTIC
    if operation is LifecycleOperation.DELETE:
        if observation.disposition is ObservationDisposition.ABSENT:
            return OutcomeClassification.SUCCESS
        return OutcomeClassification.RETRYABLE
    if observation.disposition is ObservationDisposition.READY:
        return OutcomeClassification.SUCCESS
    return OutcomeClassification.RETRYABLE
