"""Conditional step checkpoint contract."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agentic_harness.execution.durable.errors import DurableValidationError


@dataclass(frozen=True, slots=True)
class StepCheckpoint:
    """Privacy-safe proof that one exact plan step committed."""

    execution_id: str
    step_id: str
    attempt: int
    plan_version: str
    input_digest: str
    target_ref: str
    completed_at: datetime
    output_ref: str | None = None
    output_digest: str | None = None
    routing_decision_ref: str | None = None
    prompt_bundle_ref: str | None = None
    prompt_version: str | None = None
    prompt_digest: str | None = None
    source: str = "executed"
    fencing_token: int | None = None

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise DurableValidationError("checkpoint attempt must be >= 1")
        if self.fencing_token is not None and self.fencing_token < 1:
            raise DurableValidationError("fencing_token must be >= 1")
        if self.completed_at.tzinfo is None:
            raise DurableValidationError("completed_at must be timezone-aware")
        if (self.output_ref is None) != (self.output_digest is None):
            raise DurableValidationError("output_ref and output_digest must be provided together")
        for field in (
            "execution_id",
            "step_id",
            "plan_version",
            "input_digest",
            "target_ref",
            "source",
        ):
            if not getattr(self, field):
                raise DurableValidationError(f"{field} is required")


__all__ = ["StepCheckpoint"]
