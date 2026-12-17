"""Errors for the routing/resilience engine."""

from __future__ import annotations


class RoutingError(Exception):
    """Base class for routing errors."""


class NoRouteError(RoutingError):
    """No router produced a usable target chain for the request."""


class ChainExhaustedError(RoutingError):
    """Every target in the chain failed and no degradation fallback applied.

    Carries the last underlying error so the caller can inspect the root cause.
    """

    def __init__(self, attempts: int, last_error: Exception | None) -> None:
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(f"route chain exhausted after {attempts} attempt(s): {last_error}")


class CircuitOpenError(RoutingError):
    """A target's circuit breaker is open; the target was skipped."""

    def __init__(self, target: str) -> None:
        self.target = target
        super().__init__(f"circuit open for target {target!r}")


class RoutePlanValidationError(RoutingError):
    """A route plan references a missing, stale, or incompatible definition."""


class SemanticRoutingUnavailable(RoutingError):
    """The optional semantic plane is unavailable; deterministic routing may continue."""


class TargetInvocationError(RoutingError):
    """A failover-eligible target failure normalized with target evidence."""

    def __init__(self, target: str, cause: Exception) -> None:
        self.target = target
        self.cause = cause
        super().__init__(f"target {target!r} failed: {type(cause).__name__}: {cause}")
