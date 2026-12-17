"""Compensation scheduling helper."""

from agentic_harness.execution.durable.contracts import CompensationCommand, ExecutionRef
from agentic_harness.execution.durable.persistence import DurableStateStore


def schedule_compensation(
    store: DurableStateStore,
    command: CompensationCommand,
) -> ExecutionRef:
    """Schedule a reference-only, idempotent compensation."""

    return store.compensate(command)


__all__ = ["schedule_compensation"]
