"""Immutable contracts for deterministic provider lifecycle replay."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

_SAFE_IDENTIFIER = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:/+-]{0,127}$")
_SAFE_STATE = re.compile(r"^[A-Z][A-Z0-9_-]{0,63}$")


class LifecycleOperation(StrEnum):
    """Provider-neutral resource operation being replayed."""

    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"


class ObservationDisposition(StrEnum):
    """Normalized meaning of one observed provider state."""

    IN_PROGRESS = "in_progress"
    READY = "ready"
    ABSENT = "absent"
    FAILED = "failed"
    DEPENDENCY_BLOCKED = "dependency_blocked"


class OutcomeClassification(StrEnum):
    """Whether a replay succeeded or ended deterministically/retryably."""

    SUCCESS = "success"
    DETERMINISTIC = "deterministic"
    RETRYABLE = "retryable"


class ReplayTermination(StrEnum):
    """Why replay evaluation stopped."""

    TARGET_REACHED = "target_reached"
    TERMINAL_FAILURE = "terminal_failure"
    TIMEOUT = "timeout"


@dataclass(frozen=True, slots=True)
class LifecycleObservation:
    """One sanitized state observation at an offset from replay start."""

    at_seconds: float
    state: str
    disposition: ObservationDisposition
    reason_code: str | None = None

    def __post_init__(self) -> None:
        normalized_offset = float(self.at_seconds)
        if not math.isfinite(normalized_offset) or normalized_offset < 0:
            raise ValueError("observation offset must be non-negative")
        object.__setattr__(self, "at_seconds", normalized_offset)
        if not _SAFE_STATE.fullmatch(self.state):
            raise ValueError("state must be a normalized uppercase label")
        if self.reason_code is not None and not _SAFE_IDENTIFIER.fullmatch(self.reason_code):
            raise ValueError("reason_code must be an opaque safe identifier")

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical, content-only observation representation."""

        return {
            "at_seconds": self.at_seconds,
            "disposition": self.disposition.value,
            "reason_code": self.reason_code,
            "state": self.state,
        }


@dataclass(frozen=True, slots=True)
class LifecycleReplayFixture:
    """Sanitized in-memory lifecycle sequence with a stable content digest."""

    fixture_id: str
    resource_kind: str
    operation: LifecycleOperation
    timeout_seconds: float
    observations: tuple[LifecycleObservation, ...]

    def __post_init__(self) -> None:
        if not _SAFE_IDENTIFIER.fullmatch(self.fixture_id):
            raise ValueError("fixture_id must be an opaque safe identifier")
        if not _SAFE_IDENTIFIER.fullmatch(self.resource_kind):
            raise ValueError("resource_kind must be an opaque safe identifier")
        normalized_timeout = float(self.timeout_seconds)
        if not math.isfinite(normalized_timeout) or normalized_timeout <= 0:
            raise ValueError("timeout_seconds must be positive")
        object.__setattr__(self, "timeout_seconds", normalized_timeout)
        if not self.observations:
            raise ValueError("a replay fixture requires at least one observation")
        offsets = tuple(observation.at_seconds for observation in self.observations)
        if offsets != tuple(sorted(offsets)):
            raise ValueError("observations must be ordered by non-decreasing offset")

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical fixture representation."""

        return {
            "fixture_id": self.fixture_id,
            "observations": [observation.as_payload() for observation in self.observations],
            "operation": self.operation.value,
            "resource_kind": self.resource_kind,
            "timeout_seconds": self.timeout_seconds,
        }

    @property
    def digest(self) -> str:
        """Return the SHA-256 digest of all replay inputs."""

        return _digest(self.as_payload())


@dataclass(frozen=True, slots=True)
class ReplayedObservation:
    """One evaluated observation and its deterministic classification."""

    sequence: int
    at_seconds: float
    state: str
    disposition: ObservationDisposition
    classification: OutcomeClassification
    reason_code: str | None = None

    def as_payload(self) -> dict[str, Any]:
        """Return the canonical evaluated observation representation."""

        return {
            "at_seconds": self.at_seconds,
            "classification": self.classification.value,
            "disposition": self.disposition.value,
            "reason_code": self.reason_code,
            "sequence": self.sequence,
            "state": self.state,
        }


@dataclass(frozen=True, slots=True)
class LifecycleReplayReport:
    """Digest-bound evidence emitted by one deterministic replay."""

    fixture_id: str
    fixture_digest: str
    operation: LifecycleOperation
    classification: OutcomeClassification
    termination: ReplayTermination
    elapsed_seconds: float
    observations: tuple[ReplayedObservation, ...]
    report_digest: str

    @classmethod
    def create(
        cls,
        *,
        fixture: LifecycleReplayFixture,
        classification: OutcomeClassification,
        termination: ReplayTermination,
        elapsed_seconds: float,
        observations: tuple[ReplayedObservation, ...],
    ) -> LifecycleReplayReport:
        """Build a report whose digest binds the fixture and evaluated evidence."""

        payload = _report_payload(
            fixture_id=fixture.fixture_id,
            fixture_digest=fixture.digest,
            operation=fixture.operation,
            classification=classification,
            termination=termination,
            elapsed_seconds=elapsed_seconds,
            observations=observations,
        )
        return cls(
            fixture_id=fixture.fixture_id,
            fixture_digest=fixture.digest,
            operation=fixture.operation,
            classification=classification,
            termination=termination,
            elapsed_seconds=elapsed_seconds,
            observations=observations,
            report_digest=_digest(payload),
        )

    @property
    def succeeded(self) -> bool:
        """Return whether the operation reached its target state."""

        return self.classification is OutcomeClassification.SUCCESS

    @property
    def retryable(self) -> bool:
        """Return whether a fresh provider observation could change the outcome."""

        return self.classification is OutcomeClassification.RETRYABLE

    def verify(self, fixture: LifecycleReplayFixture) -> bool:
        """Verify both fixture binding and report-content integrity."""

        if self.fixture_id != fixture.fixture_id or self.fixture_digest != fixture.digest:
            return False
        payload = _report_payload(
            fixture_id=self.fixture_id,
            fixture_digest=self.fixture_digest,
            operation=self.operation,
            classification=self.classification,
            termination=self.termination,
            elapsed_seconds=self.elapsed_seconds,
            observations=self.observations,
        )
        return self.report_digest == _digest(payload)


def _report_payload(
    *,
    fixture_id: str,
    fixture_digest: str,
    operation: LifecycleOperation,
    classification: OutcomeClassification,
    termination: ReplayTermination,
    elapsed_seconds: float,
    observations: tuple[ReplayedObservation, ...],
) -> dict[str, Any]:
    return {
        "classification": classification.value,
        "elapsed_seconds": elapsed_seconds,
        "fixture_digest": fixture_digest,
        "fixture_id": fixture_id,
        "observations": [observation.as_payload() for observation in observations],
        "operation": operation.value,
        "termination": termination.value,
    }


def _digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
