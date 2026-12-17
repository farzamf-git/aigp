"""Typed failures owned by the Durable capability."""

from __future__ import annotations


class DurableError(Exception):
    """Base class for durable-execution errors."""


class DurableValidationError(DurableError, ValueError):
    """A durable command, profile, or persisted transition is invalid."""


class IdempotencyConflictError(DurableError):
    """An idempotency key was reused for a different request."""


class InvalidLifecycleTransitionError(DurableError):
    """A lifecycle command cannot be applied to the current execution state."""


class ClaimConflictError(DurableError):
    """A step already has an unexpired claim owned by another worker."""


class StaleFencingTokenError(DurableError):
    """A stale worker attempted to mutate state after losing its lease."""


class ExecutionCancelledError(DurableError):
    """Execution was cancelled before the requested work could commit."""


class ProductionProfileError(DurableValidationError):
    """Production configuration is incomplete or permits an insecure downgrade."""


class DeadLetteredError(DurableError):
    """A run exhausted its retry budget and was parked as dead-letter.

    Carries the step that failed and the reason, so a caller can route the run to
    human review. The engine only raises this if configured to; by default it
    records the dead-letter via the checkpoint store and stops.
    """

    def __init__(self, step: str, reason: str) -> None:
        self.step = step
        self.reason = reason
        super().__init__(f"run dead-lettered at step {step!r}: {reason}")


__all__ = [
    "ClaimConflictError",
    "DeadLetteredError",
    "DurableError",
    "DurableValidationError",
    "ExecutionCancelledError",
    "IdempotencyConflictError",
    "InvalidLifecycleTransitionError",
    "ProductionProfileError",
    "StaleFencingTokenError",
]
