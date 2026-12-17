"""Lifecycle execution results."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class LifecycleStatus(StrEnum):
    """Terminal status for a lifecycle step or plan."""

    SUCCEEDED = "succeeded"
    SKIPPED = "skipped"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"


@dataclass(frozen=True, slots=True)
class StepResult:
    """Result for one lifecycle step."""

    step_id: str
    status: LifecycleStatus
    removed: tuple[str, ...] = ()
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class PlanResult:
    """Aggregate lifecycle result and evidence-friendly resource descriptions."""

    plan_id: str
    status: LifecycleStatus
    steps: tuple[StepResult, ...]

    @property
    def removed(self) -> list[str]:
        """Flatten successful cleanup descriptions in execution order."""
        return [item for step in self.steps for item in step.removed]
