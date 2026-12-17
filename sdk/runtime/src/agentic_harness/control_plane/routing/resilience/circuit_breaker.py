"""Process-local per-target circuit breaker (closed / open / half-open).

A breaker sheds load off a degraded target fast so retries and failover do not
keep hammering it (the AGENTOPS04 principle: don't amplify load on degraded
systems). Keyed by an arbitrary key (the routing engine uses provider+region+model
so throttling on one region/model doesn't trip healthy ones).

- **closed**: calls flow; consecutive failures are counted; at ``failure_threshold``
  the breaker opens.
- **open**: calls are rejected immediately (the engine skips the target and fails
  over) until ``reset_timeout`` elapses, then the breaker goes half-open.
- **half-open**: a single trial is allowed; success closes the breaker, failure
  re-opens it.

Time is injected (``clock``) so the state machine is deterministically testable.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from threading import Lock


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class _TargetBreaker:
    failure_threshold: int
    reset_timeout: float
    clock: object
    state: BreakerState = BreakerState.CLOSED
    consecutive_failures: int = 0
    opened_at: float = 0.0
    probe_in_flight: bool = False

    def _now(self) -> float:
        return self.clock()

    def allow(self) -> bool:
        if self.state is BreakerState.CLOSED:
            return True
        if self.state is BreakerState.OPEN:
            if self._now() - self.opened_at >= self.reset_timeout:
                self.state = BreakerState.HALF_OPEN
                self.probe_in_flight = True
                return True  # allow one trial
            return False
        # Exactly one caller owns the half-open probe. Concurrent callers fail
        # over until that probe records success/failure.
        if self.probe_in_flight:
            return False
        self.probe_in_flight = True
        return True

    def record_success(self) -> None:
        self.state = BreakerState.CLOSED
        self.consecutive_failures = 0
        self.probe_in_flight = False

    def record_failure(self) -> None:
        if self.state is BreakerState.HALF_OPEN:
            self.state = BreakerState.OPEN
            self.opened_at = self._now()
            self.probe_in_flight = False
            return
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.failure_threshold:
            self.state = BreakerState.OPEN
            self.opened_at = self._now()
            self.probe_in_flight = False

    def record_neutral(self) -> None:
        """Release a half-open probe when no provider-health verdict was made."""

        if self.state is BreakerState.HALF_OPEN:
            self.state = BreakerState.OPEN
            self.opened_at = self._now()
            self.probe_in_flight = False


class CircuitBreaker:
    """A registry of per-key breakers with a shared policy.

    ``failure_threshold`` consecutive failures open a key's breaker; it stays open
    for ``reset_timeout`` seconds, then a half-open trial decides close vs re-open.
    """

    def __init__(
        self,
        *,
        failure_threshold: int = 5,
        reset_timeout: float = 30.0,
        clock=time.monotonic,
    ) -> None:
        self._failure_threshold = failure_threshold
        self._reset_timeout = reset_timeout
        self._clock = clock
        self._breakers: dict[str, _TargetBreaker] = {}
        self._lock = Lock()

    def _get(self, key: str) -> _TargetBreaker:
        b = self._breakers.get(key)
        if b is None:
            b = _TargetBreaker(
                failure_threshold=self._failure_threshold,
                reset_timeout=self._reset_timeout,
                clock=self._clock,
            )
            self._breakers[key] = b
        return b

    def allow(self, key: str) -> bool:
        """Return True if a call to ``key`` may proceed (breaker not open)."""
        with self._lock:
            return self._get(key).allow()

    def record_success(self, key: str) -> None:
        with self._lock:
            self._get(key).record_success()

    def record_failure(self, key: str) -> None:
        with self._lock:
            self._get(key).record_failure()

    def record_neutral(self, key: str) -> None:
        """Release a half-open probe without counting a governance outcome."""

        with self._lock:
            self._get(key).record_neutral()

    def state(self, key: str) -> BreakerState:
        with self._lock:
            return self._get(key).state
