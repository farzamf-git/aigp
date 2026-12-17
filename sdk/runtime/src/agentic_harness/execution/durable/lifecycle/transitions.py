"""Backend-neutral lifecycle transition validation."""

from agentic_harness.execution.durable.contracts import ExecutionStatus
from agentic_harness.execution.durable.errors import InvalidLifecycleTransitionError

_ALLOWED = {
    ExecutionStatus.PENDING: {
        ExecutionStatus.RUNNING,
        ExecutionStatus.CANCELLED,
    },
    ExecutionStatus.RUNNING: {
        ExecutionStatus.SUSPENDED,
        ExecutionStatus.CANCELLING,
        ExecutionStatus.COMPENSATING,
        ExecutionStatus.COMPLETED,
        ExecutionStatus.FAILED,
        ExecutionStatus.DEAD_LETTERED,
        ExecutionStatus.EXPIRED,
    },
    ExecutionStatus.SUSPENDED: {
        ExecutionStatus.RUNNING,
        ExecutionStatus.CANCELLING,
        ExecutionStatus.EXPIRED,
    },
    ExecutionStatus.CANCELLING: {
        ExecutionStatus.CANCELLED,
        ExecutionStatus.COMPENSATING,
    },
    ExecutionStatus.COMPENSATING: {
        ExecutionStatus.COMPLETED,
        ExecutionStatus.FAILED,
        ExecutionStatus.DEAD_LETTERED,
    },
}


def validate_status_transition(
    current: ExecutionStatus,
    target: ExecutionStatus,
) -> None:
    """Reject lifecycle movement not owned by Durable."""

    if current == target:
        return
    if target not in _ALLOWED.get(current, set()):
        raise InvalidLifecycleTransitionError(
            f"invalid durable lifecycle transition {current.value!r} -> {target.value!r}"
        )


__all__ = ["validate_status_transition"]
