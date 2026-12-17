"""Request-time budget guard and post-invocation reconciliation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from agentic_harness.governance.finops.contracts.models import (
    AllocationContext,
    BudgetAction,
    BudgetDecision,
    BudgetPolicy,
    BudgetWindow,
    BudgetWindowRef,
    CostEstimate,
    CostReservation,
    EnforcementMode,
    PricingStatus,
    ReservationRequest,
    UsageEvent,
)

if TYPE_CHECKING:
    from agentic_harness.governance.finops.evidence.service import FinOpsEvidence
    from agentic_harness.shared.contracts import SafeReference


class BudgetDenied(RuntimeError):
    """Raised by hosts that choose exception-based denial handling."""

    def __init__(self, decision: BudgetDecision) -> None:
        super().__init__(decision.reason)
        self.decision = decision


class BudgetContention(RuntimeError):
    """Bounded hold retries ran out on write conflicts; nothing was decided on budget."""


def _window_key(
    window: BudgetWindow,
    allocation: AllocationContext,
    now: datetime,
) -> str:
    if window is BudgetWindow.WORKFLOW:
        return f"workflow:{allocation.workflow_ref or 'unscoped'}"
    if window is BudgetWindow.DAY:
        return f"day:{now.date().isoformat()}"
    return f"month:{now:%Y-%m}"


_ACTION_RANK = (
    BudgetAction.ALLOW,
    BudgetAction.NOTIFY,
    BudgetAction.OWNER_ALERT,
    BudgetAction.DEGRADE,
    BudgetAction.DENY,
)


class BudgetGuard:
    """Estimate, reserve, classify, and reconcile cost around invocations."""

    @staticmethod
    def _ladder(ratio: Decimal, policy: BudgetPolicy) -> BudgetAction:
        if ratio >= 1:
            return BudgetAction.DENY
        if ratio >= policy.degrade_ratio:
            return BudgetAction.DEGRADE
        if ratio >= policy.owner_alert_ratio:
            return BudgetAction.OWNER_ALERT
        if ratio >= policy.notify_ratio:
            return BudgetAction.NOTIFY
        return BudgetAction.ALLOW

    def __init__(self, ledger, *, clock=None) -> None:
        self._ledger = ledger
        self._clock = clock or (lambda: datetime.now(UTC))

    def reserve(
        self,
        *,
        estimate: CostEstimate,
        allocation: AllocationContext,
        policy: BudgetPolicy,
        reservation_id: str | None = None,
        reservation_timeout: timedelta | None = None,
        correlation_ref: str | None = None,
        session_id: str | None = None,
        trace_id: str | None = None,
    ) -> BudgetDecision:
        amount = (
            max(estimate.amount, policy.unknown_rate_reserve)
            if estimate.pricing_status is not PricingStatus.PRICED
            else estimate.amount
        )
        if amount <= 0:
            amount = policy.unknown_rate_reserve
        if amount > policy.single_request_limit:
            enforced = policy.mode is EnforcementMode.ENFORCE
            return BudgetDecision(
                allowed=not enforced,
                action=BudgetAction.DENY,
                enforced=enforced,
                reason="single-request-limit-exceeded",
                estimate=estimate,
            )
        now = self._clock()
        scope_refs = allocation.budget_scope_refs(required=policy.required_scopes)
        owners = {ref.scope: ref.subject_ref for ref in scope_refs}
        windows = tuple(
            BudgetWindowRef(
                scope=limit.scope,
                subject_ref=owners.get(limit.scope),
                window=limit.window,
                key=_window_key(limit.window, allocation, now),
                limit=limit.amount,
                on_breach=limit.on_breach,
            )
            for limit in policy.limits
        )
        missing_limits = sorted(
            {window.scope.value for window in windows if window.subject_ref is None}
        )
        if missing_limits:
            raise ValueError(
                "budget limits reference unavailable ownership scopes: " + ", ".join(missing_limits)
            )
        request = ReservationRequest(
            **({"reservation_id": reservation_id} if reservation_id else {}),
            subject_ref=allocation.budget_subject_ref,
            amount=amount,
            currency=policy.currency,
            windows=windows,
            scope_refs=scope_refs,
            allocation=allocation,
            estimate=estimate,
            expires_at=(now + reservation_timeout if reservation_timeout else None),
            correlation_ref=correlation_ref,
            session_id=session_id,
            trace_id=trace_id,
        )
        enforce = policy.mode is EnforcementMode.ENFORCE
        reservation = self._ledger.reserve(request, enforce_limits=enforce)
        if reservation is None:
            return BudgetDecision(
                allowed=False,
                action=BudgetAction.DENY,
                enforced=True,
                reason="aggregate-budget-limit-exceeded",
                estimate=estimate,
            )
        snapshots = self._ledger.snapshots(reservation)
        ratios = [snapshot.projected / snapshot.limit for snapshot in snapshots]
        maximum_ratio = max(ratios, default=Decimal("0"))
        # Past its limit a level takes its own breach action; below it the ratio ladder applies.
        actions = [
            window.on_breach if ratio >= 1 and not window.enforced else self._ladder(ratio, policy)
            for window, ratio in zip(reservation.windows, ratios, strict=True)
        ]
        action = max(actions, key=_ACTION_RANK.index, default=BudgetAction.ALLOW)
        allowed = not (enforce and action is BudgetAction.DENY)
        if not allowed:
            self._ledger.release(reservation)
            reservation = None
        return BudgetDecision(
            allowed=allowed,
            action=action,
            enforced=enforce,
            reason=f"budget-{action.value}",
            estimate=estimate,
            reservation=reservation,
            maximum_ratio=maximum_ratio,
        )

    def commit(self, reservation: CostReservation, event: UsageEvent) -> CostReservation:
        return self._ledger.commit(reservation, event.estimate.amount)

    def commit_with_usage(
        self,
        reservation: CostReservation,
        event: UsageEvent,
        *,
        conservative: bool = False,
    ) -> bool:
        """Settle and durably enqueue when the selected ledger supports an outbox."""

        durable_commit = getattr(self._ledger, "commit_with_usage", None)
        amount = reservation.amount if conservative else event.estimate.amount
        if callable(durable_commit):
            durable_commit(reservation, amount, event)
            return True
        self._ledger.commit(reservation, amount)
        return False

    def commit_reserved(self, reservation: CostReservation) -> CostReservation:
        """Conservatively charge the reserve when dispatch outcome is unknown."""

        return self._ledger.commit(reservation, reservation.amount)

    def enqueue_usage(self, event: UsageEvent) -> bool:
        """Durably enqueue an unreserved fact when the ledger owns an outbox."""

        enqueue = getattr(self._ledger, "enqueue_usage", None)
        if not callable(enqueue):
            return False
        enqueue(event)
        return True

    def release(self, reservation: CostReservation) -> CostReservation:
        return self._ledger.release(reservation)

    def release_many(
        self,
        reservations: tuple[CostReservation, ...],
    ) -> tuple[CostReservation, ...]:
        return self._ledger.release_many(reservations)

    def bind_runtime_session(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        timeout: timedelta,
    ) -> None:
        """Persist a Runtime correlation while retaining the reservation."""

        if timeout <= timedelta(0):
            raise ValueError("Runtime usage timeout must be positive")
        self._ledger.bind_runtime_session(
            reservation,
            resource_arn=resource_arn,
            session_id=session_id,
            timeout=timeout,
        )

    def complete_runtime_session_interaction(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
    ) -> None:
        self._ledger.complete_runtime_session_interaction(
            reservation,
            resource_arn=resource_arn,
            session_id=session_id,
            completed_at=self._clock(),
        )

    def reconcile_runtime_session(
        self,
        *,
        resource_arn: str,
        session_id: str,
        actual_amount: Decimal,
        observation_ref: str | None = None,
    ) -> CostReservation | None:
        return self._ledger.reconcile_runtime_session(
            resource_arn=resource_arn,
            session_id=session_id,
            actual_amount=actual_amount,
            observed_at=self._clock(),
            observation_ref=observation_ref,
        )

    def reconcile_runtime_session_with_usage(
        self,
        *,
        resource_arn: str,
        session_id: str,
        event: UsageEvent,
    ) -> tuple[CostReservation | None, bool]:
        durable = all(
            callable(getattr(self._ledger, method, None))
            for method in ("commit_with_usage", "enqueue_usage")
        )
        reconcile = self._ledger.reconcile_runtime_session
        arguments = {
            "resource_arn": resource_arn,
            "session_id": session_id,
            "actual_amount": event.estimate.amount,
            "observed_at": self._clock(),
            "observation_ref": event.event_id,
        }
        reservation = (
            reconcile(**arguments, usage_event=event) if durable else reconcile(**arguments)
        )
        return reservation, durable

    def runtime_reservation(
        self,
        *,
        resource_arn: str,
        session_id: str,
    ) -> CostReservation | None:
        return self._ledger.runtime_reservation(
            resource_arn=resource_arn,
            session_id=session_id,
        )

    def runtime_inventory(self, resource_arn: str):
        return self._ledger.runtime_inventory(resource_arn)

    def finalize_expired_runtime_sessions(
        self,
        *,
        limit: int,
    ) -> tuple[CostReservation, ...]:
        return self._ledger.finalize_expired_runtime_sessions(
            now=self._clock(),
            limit=limit,
        )

    def expired_gateway_reservations(
        self,
        *,
        limit: int,
    ) -> tuple[CostReservation, ...]:
        loader = getattr(self._ledger, "expired_gateway_reservations", None)
        if not callable(loader):
            return ()
        return tuple(loader(limit=limit))


class FinOpsController:
    """Coordinate budget state, durable usage facts, and telemetry hooks."""

    def __init__(
        self,
        guard: BudgetGuard,
        usage_sink,
        *,
        event_hook=None,
        evidence: FinOpsEvidence | None = None,
    ) -> None:
        self._guard = guard
        self._usage_sink = usage_sink
        self._event_hook = event_hook or (lambda _name, _fields: None)
        self._evidence = evidence

    def begin(
        self,
        *,
        estimate: CostEstimate,
        allocation: AllocationContext,
        policy: BudgetPolicy,
        evidence_references: tuple[SafeReference, ...] = (),
        reservation_id: str | None = None,
        reservation_timeout: timedelta | None = None,
        correlation_ref: str | None = None,
        session_id: str | None = None,
        trace_id: str | None = None,
    ) -> BudgetDecision:
        decision = self._guard.reserve(
            estimate=estimate,
            allocation=allocation,
            policy=policy,
            reservation_id=reservation_id,
            reservation_timeout=reservation_timeout,
            correlation_ref=correlation_ref,
            session_id=session_id,
            trace_id=trace_id,
        )
        self._emit(
            "finops.budget.decision",
            {
                "action": decision.action.value,
                "allowed": decision.allowed,
                "enforced": decision.enforced,
                "reason": decision.reason,
                "pricing_status": estimate.pricing_status.value,
                **allocation.metric_dimensions(),
            },
        )
        if self._evidence is not None:
            self._evidence.budget_decision(
                action=decision.action.value,
                allowed=decision.allowed,
                enforced=decision.enforced,
                reason_code=decision.reason,
                pricing_status=estimate.pricing_status.value,
                references=evidence_references,
            )
        return decision

    def expired_gateway_reservations(
        self,
        *,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        """Return orphan-safe Gateway reservations when the ledger supports it."""

        return self._guard.expired_gateway_reservations(limit=limit)

    def complete(
        self,
        reservation: CostReservation,
        event: UsageEvent,
        *,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> None:
        durable = self._guard.commit_with_usage(reservation, event)
        if not durable:
            self._usage_sink.append(event)
        self._emit_usage(event, evidence_references=evidence_references)

    def failed_after_dispatch(
        self,
        reservation: CostReservation,
        event: UsageEvent,
        *,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> None:
        durable = self._guard.commit_with_usage(
            reservation,
            event,
            conservative=True,
        )
        if not durable:
            self._usage_sink.append(event)
        self._emit_usage(event, evidence_references=evidence_references)

    def release(self, reservation: CostReservation) -> None:
        self._guard.release(reservation)
        self._emit(
            "finops.budget.release",
            {
                "application": reservation.allocation.application,
                "environment": reservation.allocation.environment,
                "use_case": reservation.allocation.use_case,
            },
        )

    def release_many(self, reservations: tuple[CostReservation, ...]) -> None:
        """Atomically release a related pre-dispatch reservation set."""

        released = self._guard.release_many(reservations)
        for reservation in released:
            self._emit(
                "finops.budget.release",
                {
                    "application": reservation.allocation.application,
                    "environment": reservation.allocation.environment,
                    "use_case": reservation.allocation.use_case,
                    "release_set_size": len(released),
                },
            )

    def settle_conservative(self, reservation: CostReservation) -> None:
        """Commit the admission reserve without fabricating provider usage.

        Asynchronous AWS usage logs remain the source of the immutable usage
        fact. This only prevents the request-time budget ledger from releasing
        spend while that delayed provider telemetry is in flight.
        """

        self._guard.commit_reserved(reservation)
        self._emit(
            "finops.budget.settled",
            {
                "application": reservation.allocation.application,
                "environment": reservation.allocation.environment,
                "use_case": reservation.allocation.use_case,
                "settlement": "conservative-pre-reservation",
            },
        )

    def defer_runtime_settlement(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        timeout: timedelta,
    ) -> None:
        """Keep a Runtime reserve open until USAGE_LOGS or a bounded timeout."""

        self._guard.bind_runtime_session(
            reservation,
            resource_arn=resource_arn,
            session_id=session_id,
            timeout=timeout,
        )
        self._emit(
            "finops.runtime.reservation.deferred",
            {
                "application": reservation.allocation.application,
                "environment": reservation.allocation.environment,
                "use_case": reservation.allocation.use_case,
                "timeout_seconds": int(timeout.total_seconds()),
            },
        )

    def reconcile_runtime(
        self,
        event: UsageEvent,
        *,
        resource_arn: str,
        session_id: str,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> bool:
        """Atomically replace the estimate and append one immutable actual fact."""

        reservation, durable = self._guard.reconcile_runtime_session_with_usage(
            resource_arn=resource_arn,
            session_id=session_id,
            event=event,
        )
        if reservation is None:
            return False
        if not durable:
            self._usage_sink.append(event)
        self._emit_usage(event, evidence_references=evidence_references)
        return True

    def complete_runtime_interaction(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
    ) -> None:
        """Start the usage quiet period only after provider dispatch completes."""

        self._guard.complete_runtime_session_interaction(
            reservation,
            resource_arn=resource_arn,
            session_id=session_id,
        )
        self._emit(
            "finops.runtime.interaction.completed",
            {
                "application": reservation.allocation.application,
                "environment": reservation.allocation.environment,
                "use_case": reservation.allocation.use_case,
            },
        )

    def finalize_expired_runtime_reservations(
        self,
        *,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        """Commit conservative estimates only after the telemetry deadline."""

        reservations = self._guard.finalize_expired_runtime_sessions(
            limit=limit,
        )
        for reservation in reservations:
            self._emit(
                "finops.runtime.reservation.timeout",
                {
                    "application": reservation.allocation.application,
                    "environment": reservation.allocation.environment,
                    "use_case": reservation.allocation.use_case,
                },
            )
        return reservations

    def runtime_reservation(
        self,
        *,
        resource_arn: str,
        session_id: str,
    ) -> CostReservation | None:
        """Return a pending Runtime reservation with its allocation context."""

        return self._guard.runtime_reservation(
            resource_arn=resource_arn,
            session_id=session_id,
        )

    def runtime_inventory(self, resource_arn: str):
        """Return deployment-owned Runtime attribution for one ARN."""

        return self._guard.runtime_inventory(resource_arn)

    def record_unreserved(
        self,
        event: UsageEvent,
        *,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> None:
        if not self._guard.enqueue_usage(event):
            self._usage_sink.append(event)
        self._emit_usage(event, evidence_references=evidence_references)

    def _emit_usage(
        self,
        event: UsageEvent,
        *,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> None:
        cost_microunits = int((event.estimate.amount * Decimal("1000000")).to_integral_value())
        self._emit(
            "finops.usage",
            {
                "kind": event.kind.value,
                "service": event.service,
                "operation": event.operation,
                "outcome": event.outcome,
                "pricing_status": event.estimate.pricing_status.value,
                "cost_microunits": cost_microunits,
                "currency": event.estimate.currency,
                **event.allocation.metric_dimensions(),
            },
        )
        if self._evidence is not None:
            self._evidence.usage(
                kind=event.kind.value,
                service=event.service,
                operation=event.operation,
                outcome=event.outcome,
                pricing_status=event.estimate.pricing_status.value,
                currency=event.estimate.currency,
                references=evidence_references,
            )

    def _emit(self, name: str, fields: dict) -> None:
        try:
            self._event_hook(name, fields)
        except Exception:
            return
