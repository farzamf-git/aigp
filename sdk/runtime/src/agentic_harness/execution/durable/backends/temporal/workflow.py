"""Contracts for deterministic Workflow code."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class WorkflowStepScheduler(Protocol):
    """Schedules one recorded Activity; contains no network/business logic."""

    async def schedule_step(
        self,
        execution_ref: str,
        step_id: str,
        attempt: int,
    ) -> str: ...


__all__ = ["WorkflowStepScheduler"]
