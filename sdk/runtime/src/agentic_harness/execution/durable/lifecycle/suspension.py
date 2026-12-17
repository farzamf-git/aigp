"""Generic external-wait lifecycle helpers."""

from agentic_harness.execution.durable.contracts import (
    ExecutionRef,
    ExternalWait,
    ResumeCommand,
    SuspendCommand,
)
from agentic_harness.execution.durable.persistence import DurableStateStore


def suspend_execution(
    store: DurableStateStore,
    command: SuspendCommand,
    wait: ExternalWait,
) -> ExecutionRef:
    """Persist a generic wait without importing HITL or application types."""

    return store.suspend(command, wait)


def resume_execution(
    store: DurableStateStore,
    command: ResumeCommand,
) -> ExecutionRef:
    """Resume idempotently after the owning service resolves the wait."""

    return store.resume(command)


__all__ = ["resume_execution", "suspend_execution"]
