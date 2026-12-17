"""Stable failure classes used by retry and evidence policies."""

from agentic_harness.execution.durable.errors import (
    DurableValidationError,
    ExecutionCancelledError,
)


def classify_failure(exc: BaseException) -> tuple[str, bool]:
    """Return a stable class and whether a retry may be safe."""

    if isinstance(exc, ExecutionCancelledError):
        return "cancellation", False
    if isinstance(exc, (DurableValidationError, ValueError, TypeError)):
        return "validation", False
    if isinstance(exc, TimeoutError):
        return "timeout", True
    if isinstance(exc, PermissionError):
        return "authorization", False
    if isinstance(exc, ConnectionError):
        return "infrastructure", True
    return "unknown", True


__all__ = ["classify_failure"]
