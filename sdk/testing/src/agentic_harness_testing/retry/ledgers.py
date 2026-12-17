"""Local bounded ledgers coordinating budgets and attempts across all layers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from time import monotonic

from agentic_harness_testing.contracts import (
    AttemptDecision,
    AttemptDecisionKind,
    BudgetReservation,
    FailureClass,
    FailureClassification,
    OperationAttempt,
    ProbeDefinition,
    ProbeUsage,
    SideEffectClass,
)


class BudgetExceededError(RuntimeError):
    """Raised before a charge would exceed a declared probe budget."""


class RetryAmplificationError(ValueError):
    """Raised when nested retry layers exceed one shared attempt ceiling."""


@dataclass(slots=True)
class _BudgetState:
    reservation: BudgetReservation
    started_at: float
    usage: ProbeUsage


def _add_usage(left: ProbeUsage, right: ProbeUsage) -> ProbeUsage:
    return ProbeUsage(
        provider_calls=left.provider_calls + right.provider_calls,
        aws_read_calls=left.aws_read_calls + right.aws_read_calls,
        aws_mutation_calls=left.aws_mutation_calls + right.aws_mutation_calls,
        model_calls=left.model_calls + right.model_calls,
        input_tokens=left.input_tokens + right.input_tokens,
        output_tokens=left.output_tokens + right.output_tokens,
        estimated_cost_usd=left.estimated_cost_usd + right.estimated_cost_usd,
        retry_events=left.retry_events + right.retry_events,
        waiter_polls=left.waiter_polls + right.waiter_polls,
    )


class InMemoryBudgetLedger:
    """Reserve and charge immutable probe budgets without external services."""

    _USAGE_FIELDS = (
        "provider_calls",
        "aws_read_calls",
        "aws_mutation_calls",
        "model_calls",
        "input_tokens",
        "output_tokens",
        "estimated_cost_usd",
        "retry_events",
        "waiter_polls",
    )

    def __init__(self, *, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._states: dict[str, _BudgetState] = {}
        self._sequence = 0

    def reserve(self, probe: ProbeDefinition) -> BudgetReservation:
        """Reserve a probe's declared ceiling before any operation starts."""

        self._sequence += 1
        reservation = BudgetReservation(
            reservation_id=f"budget:{probe.probe_id}:{self._sequence}",
            probe_id=probe.probe_id,
            budget=probe.budget,
        )
        self._states[reservation.reservation_id] = _BudgetState(
            reservation=reservation,
            started_at=self._clock(),
            usage=ProbeUsage(),
        )
        return reservation

    def consume(
        self,
        usage: ProbeUsage,
        *,
        reservation_id: str | None = None,
    ) -> None:
        """Atomically charge usage, rejecting the prospective charge first."""

        state = self._resolve(reservation_id)
        self._check_wall_clock(state)
        prospective = _add_usage(state.usage, usage)
        exceeded = [
            field
            for field in self._USAGE_FIELDS
            if getattr(prospective, field) > getattr(state.reservation.budget, field)
        ]
        if exceeded:
            raise BudgetExceededError(
                f"probe {state.reservation.probe_id!r} budget exceeded: {', '.join(exceeded)}"
            )
        state.usage = prospective

    def usage(self, reservation_id: str) -> ProbeUsage:
        """Return the immutable cumulative usage for a reservation."""

        state = self._states.get(reservation_id)
        if state is None:
            raise KeyError(f"unknown budget reservation: {reservation_id}")
        self._check_wall_clock(state)
        return state.usage

    def remaining(self, reservation_id: str) -> ProbeUsage:
        """Return non-negative remaining count/cost allowances."""

        state = self._states.get(reservation_id)
        if state is None:
            raise KeyError(f"unknown budget reservation: {reservation_id}")
        self._check_wall_clock(state)
        budget = state.reservation.budget
        usage = state.usage
        return ProbeUsage(
            **{
                field: getattr(budget, field) - getattr(usage, field)
                for field in self._USAGE_FIELDS
            }
        )

    def _resolve(self, reservation_id: str | None) -> _BudgetState:
        if reservation_id is not None:
            state = self._states.get(reservation_id)
            if state is None:
                raise KeyError(f"unknown budget reservation: {reservation_id}")
            return state
        if len(self._states) != 1:
            raise ValueError("reservation_id is required unless exactly one reservation exists")
        return next(iter(self._states.values()))

    def _check_wall_clock(self, state: _BudgetState) -> None:
        if self._clock() - state.started_at > state.reservation.budget.wall_clock_seconds:
            raise BudgetExceededError(
                f"probe {state.reservation.probe_id!r} wall-clock budget exceeded"
            )


@dataclass(frozen=True, slots=True)
class RetryLayerAllocation:
    """Total attempts consumed by nested execution layers for one operation."""

    engine_attempts: int = 1
    adapter_attempts: int = 1
    sdk_attempts: int = 1
    shared_max_attempts: int = 2

    def __post_init__(self) -> None:
        values = (self.engine_attempts, self.adapter_attempts, self.sdk_attempts)
        if any(value < 1 for value in values):
            raise RetryAmplificationError("every retry layer must declare at least one attempt")
        if self.shared_max_attempts not in {1, 2}:
            raise RetryAmplificationError("shared_max_attempts must be one or two")
        retry_events = sum(value - 1 for value in values)
        if 1 + retry_events > self.shared_max_attempts:
            raise RetryAmplificationError(
                "nested retry layers exceed the shared total-attempt ceiling"
            )


def sdk_retry_settings(*, shared_ledger_owns_retries: bool = True) -> Mapping[str, object]:
    """Return provider-neutral SDK settings that prevent nested retry multiplication."""

    if shared_ledger_owns_retries:
        return {"max_attempts": 1, "mode": "standard"}
    return {"max_attempts": 2, "mode": "standard"}


@dataclass(slots=True)
class _AttemptState:
    max_retry_events: int
    decisions: dict[int, AttemptDecision]
    last_failure: FailureClassification | None = None


class InMemoryAttemptLedger:
    """Authorize all engine, adapter, and SDK attempts from one local ledger."""

    def __init__(self, *, run_retry_ceiling: int = 2) -> None:
        if not 0 <= run_retry_ceiling <= 4:
            raise ValueError("run_retry_ceiling must be between zero and four")
        self._run_retry_ceiling = run_retry_ceiling
        self._run_retry_events = 0
        self._states: dict[str, _AttemptState] = {}

    def register(self, operation_id: str, *, max_retry_events: int = 1) -> None:
        """Register one logical operation and its smaller per-operation ceiling."""

        if not 0 <= max_retry_events <= 1:
            raise ValueError("operations may declare at most one retry event")
        if operation_id in self._states:
            raise ValueError(f"operation is already registered: {operation_id}")
        self._states[operation_id] = _AttemptState(
            max_retry_events=max_retry_events,
            decisions={},
        )

    def record_failure(
        self,
        operation_id: str,
        failure: FailureClassification,
    ) -> None:
        """Record the sanitized failure that controls the next attempt."""

        self._state(operation_id).last_failure = failure

    def authorize(self, operation: OperationAttempt) -> AttemptDecision:
        """Return a deterministic, idempotent authorization for an attempt."""

        state = self._state(operation.operation_id)
        existing = state.decisions.get(operation.attempt_number)
        if existing is not None:
            return existing
        decision = self._decide(operation, state)
        state.decisions[operation.attempt_number] = decision
        if decision.decision is AttemptDecisionKind.ALLOW and operation.attempt_number > 1:
            self._run_retry_events += 1
        return decision

    def _decide(self, operation: OperationAttempt, state: _AttemptState) -> AttemptDecision:
        remaining = max(0, self._run_retry_ceiling - self._run_retry_events)
        if operation.attempt_number == 1:
            return AttemptDecision(
                decision=AttemptDecisionKind.ALLOW,
                reason="initial attempt",
                remaining_retry_events=remaining,
            )
        initial = state.decisions.get(1)
        if initial is None or initial.decision is not AttemptDecisionKind.ALLOW:
            return self._deny("retry cannot precede an authorized initial attempt", remaining)
        if operation.attempt_number > 2:
            return self._deny("operation total-attempt ceiling reached", remaining)
        if operation.side_effect in {SideEffectClass.MODEL, SideEffectClass.BUSINESS}:
            return self._deny(
                "model and business side effects are never retried automatically", remaining
            )
        if not operation.idempotent:
            return self._deny("automatic retries require an idempotent operation", remaining)
        if state.max_retry_events == 0:
            return self._deny("operation has no retry budget", remaining)
        if self._run_retry_events >= self._run_retry_ceiling:
            return self._deny("run retry-event ceiling reached", 0)
        if state.last_failure is None:
            return self._deny("retry requires a recorded failure classification", remaining)
        if not state.last_failure.retryable:
            return self._deny(
                f"{state.last_failure.failure_class.value} failures are not retryable",
                remaining,
            )
        if state.last_failure.failure_class not in {
            FailureClass.THROTTLING,
            FailureClass.TRANSIENT_NETWORK,
        }:
            return self._deny("failure requires bounded polling, not operation replay", remaining)
        return AttemptDecision(
            decision=AttemptDecisionKind.ALLOW,
            reason="one idempotent transient retry authorized by shared ledger",
            remaining_retry_events=remaining - 1,
        )

    @staticmethod
    def _deny(reason: str, remaining: int) -> AttemptDecision:
        return AttemptDecision(
            decision=AttemptDecisionKind.DENY,
            reason=reason,
            remaining_retry_events=remaining,
        )

    def _state(self, operation_id: str) -> _AttemptState:
        state = self._states.get(operation_id)
        if state is None:
            raise KeyError(f"operation is not registered: {operation_id}")
        return state


@dataclass(frozen=True, slots=True)
class _FailureRecord:
    failure_fingerprint: str
    source_fingerprint: str
    state_fingerprint: str


class UnchangedFailureGuard:
    """Refuse reruns until source, configuration, authority, or state changes."""

    def __init__(self) -> None:
        self._records: dict[str, _FailureRecord] = {}

    def record(
        self,
        probe_id: str,
        *,
        failure_fingerprint: str,
        source_fingerprint: str,
        state_fingerprint: str,
    ) -> None:
        self._records[probe_id] = _FailureRecord(
            failure_fingerprint=failure_fingerprint,
            source_fingerprint=source_fingerprint,
            state_fingerprint=state_fingerprint,
        )

    def authorize(
        self,
        probe_id: str,
        *,
        failure_fingerprint: str,
        source_fingerprint: str,
        state_fingerprint: str,
    ) -> AttemptDecision:
        previous = self._records.get(probe_id)
        unchanged = previous == _FailureRecord(
            failure_fingerprint=failure_fingerprint,
            source_fingerprint=source_fingerprint,
            state_fingerprint=state_fingerprint,
        )
        return AttemptDecision(
            decision=AttemptDecisionKind.DENY if unchanged else AttemptDecisionKind.ALLOW,
            reason=(
                "failure and execution state are unchanged"
                if unchanged
                else "failure or execution state changed; one targeted confirmation is allowed"
            ),
            remaining_retry_events=0,
        )
