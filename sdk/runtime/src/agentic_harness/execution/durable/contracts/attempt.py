"""Per-step attempt records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agentic_harness.execution.durable.errors import DurableValidationError


@dataclass(frozen=True, slots=True)
class StepAttempt:
    """One failed attempt; counters are scoped to execution + step."""

    execution_id: str
    step_id: str
    attempt: int
    failure_class: str
    error_digest: str
    recorded_at: datetime
    retryable: bool = True

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise DurableValidationError("attempt must be >= 1")
        if self.recorded_at.tzinfo is None:
            raise DurableValidationError("recorded_at must be timezone-aware")


__all__ = ["StepAttempt"]
