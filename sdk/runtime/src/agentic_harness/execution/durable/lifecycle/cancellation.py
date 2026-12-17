"""Cancellation lifecycle helper."""

from agentic_harness.execution.durable.contracts import CancelCommand, ExecutionRef
from agentic_harness.execution.durable.persistence import DurableStateStore


def cancel_execution(
    store: DurableStateStore,
    command: CancelCommand,
) -> ExecutionRef:
    """Apply an idempotent cancellation command."""

    return store.cancel(command)


__all__ = ["cancel_execution"]
