"""Dependency-inverted ports for FinOps persistence, pricing, and reporting."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from agentic_harness.governance.finops.contracts.models import (
    AgentCoreAttribution,
    AwsBudgetDefinition,
    AwsBudgetStatus,
    BudgetSnapshot,
    CostQuery,
    CostReport,
    CostReservation,
    RateCardSnapshot,
    ReservationRequest,
    UsageEvent,
)


class RateCardProvider(Protocol):
    def snapshot(self) -> RateCardSnapshot:
        """Return the immutable rate card active for this process."""


class BudgetLedger(Protocol):
    def reserve(
        self,
        request: ReservationRequest,
        *,
        enforce_limits: bool = True,
    ) -> CostReservation | None:
        """Atomically reserve every requested budget window, or return None."""

    def commit(self, reservation: CostReservation, actual_amount) -> CostReservation:
        """Replace reserved cost with observed/estimated actual cost."""

    def release(self, reservation: CostReservation) -> CostReservation:
        """Release a reservation that never reached a billable boundary."""

    def release_many(
        self,
        reservations: tuple[CostReservation, ...],
    ) -> tuple[CostReservation, ...]:
        """Atomically release a related reservation set, idempotently."""

    def snapshots(self, reservation: CostReservation) -> tuple[BudgetSnapshot, ...]:
        """Read all counters touched by a reservation."""

    def bind_runtime_session(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        timeout: timedelta,
    ) -> None:
        """Bind one active interaction to an aggregate Runtime usage session."""

    def complete_runtime_session_interaction(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        completed_at: datetime,
    ) -> None:
        """Mark one interaction inactive and start its quiet timeout if last."""

    def reconcile_runtime_session(
        self,
        *,
        resource_arn: str,
        session_id: str,
        actual_amount: Decimal,
        observed_at: datetime,
        observation_ref: str | None = None,
    ) -> CostReservation | None:
        """Idempotently accumulate one provider record and reconcile late actuals."""

    def runtime_reservation(
        self,
        *,
        resource_arn: str,
        session_id: str,
    ) -> CostReservation | None:
        """Return one correlated reservation and its allocation context."""

    def finalize_expired_runtime_sessions(
        self,
        *,
        now: datetime,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        """Commit estimates for bounded correlations whose provider evidence timed out."""

    def put_runtime_inventory(
        self,
        attribution: AgentCoreAttribution,
        *,
        rates: Mapping[str, Decimal] | None = None,
        rate_card_version: str | None = None,
    ) -> None:
        """Persist immutable deployment attribution keyed by Runtime ARN."""

    def runtime_inventory(self, resource_arn: str) -> AgentCoreAttribution | None:
        """Return deployment attribution for one Runtime ARN."""


class TransactionalUsageLedger(BudgetLedger, Protocol):
    """Optional durable extension that owns the usage transactional outbox."""

    def commit_with_usage(
        self,
        reservation: CostReservation,
        actual_amount,
        event: UsageEvent,
    ) -> CostReservation:
        """Atomically settle cost and enqueue one durable usage fact."""

    def enqueue_usage(self, event: UsageEvent) -> bool:
        """Durably enqueue one unreserved usage fact by stable event id."""

    def reconcile_runtime_session(
        self,
        *,
        resource_arn: str,
        session_id: str,
        actual_amount: Decimal,
        observed_at: datetime,
        observation_ref: str | None = None,
        usage_event: UsageEvent | None = None,
    ) -> CostReservation | None:
        """Atomically accumulate one Runtime record and enqueue its usage fact."""


class AppendOnlyUsageLedger(Protocol):
    def append(self, event: UsageEvent) -> None:
        """Persist one immutable usage fact."""


class UsageSink(AppendOnlyUsageLedger, Protocol):
    """Compatibility name for the append-only operational usage ledger."""


class CostReportProvider(Protocol):
    def grouped_costs(self, query: CostQuery) -> CostReport:
        """Return normalized grouped billed costs and deterministic totals."""


class BudgetMonitor(Protocol):
    def ensure_cost_budget(
        self,
        *,
        account_id: str,
        definition: AwsBudgetDefinition,
    ) -> None:
        """Create or converge one monthly cost budget."""

    def budget_status(self, *, account_id: str, name: str) -> AwsBudgetStatus:
        """Return normalized current budget status."""
