"""Exclusive local step claims."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agentic_harness.execution.durable.errors import DurableValidationError


@dataclass(frozen=True, slots=True)
class StepClaim:
    """Lease plus monotonically increasing fencing token."""

    execution_id: str
    step_id: str
    attempt: int
    lease_owner_ref: str
    lease_expires_at: datetime
    fencing_token: int

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise DurableValidationError("claim attempt must be >= 1")
        if self.fencing_token < 1:
            raise DurableValidationError("fencing_token must be >= 1")
        if self.lease_expires_at.tzinfo is None:
            raise DurableValidationError("lease_expires_at must be timezone-aware")


__all__ = ["StepClaim"]
