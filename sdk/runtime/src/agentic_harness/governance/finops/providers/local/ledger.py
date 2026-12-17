"""Thread-safe local budget ledger used by tests and single-process hosts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import RLock

from agentic_harness.governance.finops.contracts.models import (
    SHARED_BUDGET_SCOPES,
    AgentCoreAttribution,
    BudgetSnapshot,
    BudgetWindowRef,
    CostReservation,
    ReservationRequest,
    ReservationStatus,
)


@dataclass
class _Counter:
    limit: Decimal
    reserved: Decimal = Decimal("0")
    spent: Decimal = Decimal("0")


@dataclass
class _RuntimeSession:
    reservations: dict[str, CostReservation] = field(default_factory=dict)
    active_reservation_ids: set[str] = field(default_factory=set)
    timeout: timedelta = timedelta(minutes=15)
    expires_at: datetime | None = None
    observed_amount: Decimal = Decimal("0")
    status: str = "active"
    observation_refs: set[str] = field(default_factory=set)


class InMemoryBudgetLedger:
    """Atomic multi-window reservations with idempotent commit/release."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._counters: dict[tuple[str, ...], _Counter] = {}
        self._reservations: dict[str, CostReservation] = {}
        self._actuals: dict[str, Decimal] = {}
        self._gateway_expirations: dict[str, datetime] = {}
        self._runtime_sessions: dict[tuple[str, str], _RuntimeSession] = {}
        self._runtime_inventory: dict[str, AgentCoreAttribution] = {}

    @staticmethod
    def _counter_key(
        reservation: ReservationRequest | CostReservation,
        window: BudgetWindowRef,
    ) -> tuple[str, ...]:
        allocation = reservation.allocation
        shared = window.scope.value in SHARED_BUDGET_SCOPES
        return (
            "v2",
            "_" if shared else allocation.application,
            allocation.environment,
            window.scope.value,
            "_" if shared else allocation.tenant_ref or "_",
            window.subject_ref or reservation.subject_ref,
            window.key,
        )

    def reserve(
        self,
        request: ReservationRequest,
        *,
        enforce_limits: bool = True,
    ) -> CostReservation | None:
        with self._lock:
            existing = self._reservations.get(request.reservation_id)
            if existing is not None:
                if (
                    existing.subject_ref != request.subject_ref
                    or existing.amount != request.amount
                    or existing.currency != request.currency
                    or existing.windows != request.windows
                    or existing.allocation != request.allocation
                    or existing.estimate != request.estimate
                ):
                    raise ValueError("reservation id was reused with different request data")
                return existing
            counters = [
                self._counters.setdefault(
                    self._counter_key(request, window),
                    _Counter(limit=window.limit),
                )
                for window in request.windows
            ]
            if enforce_limits and any(
                window.enforced and counter.spent + counter.reserved + request.amount > window.limit
                for counter, window in zip(counters, request.windows, strict=True)
            ):
                return None
            for counter, window in zip(counters, request.windows, strict=True):
                counter.limit = window.limit
                counter.reserved += request.amount
            reservation = CostReservation(
                reservation_id=request.reservation_id,
                subject_ref=request.subject_ref,
                amount=request.amount,
                currency=request.currency,
                windows=request.windows,
                scope_refs=request.scope_refs,
                allocation=request.allocation,
                estimate=request.estimate,
            )
            self._reservations[reservation.reservation_id] = reservation
            if request.expires_at is not None:
                self._gateway_expirations[reservation.reservation_id] = request.expires_at
            return reservation

    def commit(
        self,
        reservation: CostReservation,
        actual_amount: Decimal | str,
    ) -> CostReservation:
        actual = Decimal(str(actual_amount))
        if actual < 0 or not actual.is_finite():
            raise ValueError("actual amount must be finite and non-negative")
        with self._lock:
            return self._set_actual_locked(reservation, actual)

    def _set_actual_locked(
        self,
        reservation: CostReservation,
        actual: Decimal,
    ) -> CostReservation:
        stored = self._reservations.get(reservation.reservation_id)
        if stored is None:
            raise KeyError(f"unknown reservation {reservation.reservation_id}")
        if stored.status is ReservationStatus.RELEASED:
            return stored
        previous = self._actuals.get(stored.reservation_id, Decimal("0"))
        if stored.status is ReservationStatus.RESERVED:
            for window in stored.windows:
                counter = self._counters[self._counter_key(stored, window)]
                counter.reserved -= stored.amount
                counter.spent += actual
        else:
            delta = actual - previous
            for window in stored.windows:
                self._counters[self._counter_key(stored, window)].spent += delta
        committed = stored.model_copy(update={"status": ReservationStatus.COMMITTED})
        self._actuals[stored.reservation_id] = actual
        self._gateway_expirations.pop(stored.reservation_id, None)
        self._reservations[stored.reservation_id] = committed
        return committed

    def release(self, reservation: CostReservation) -> CostReservation:
        return self.release_many((reservation,))[0]

    def release_many(
        self,
        reservations: tuple[CostReservation, ...],
    ) -> tuple[CostReservation, ...]:
        with self._lock:
            unique: dict[str, CostReservation] = {}
            for reservation in reservations:
                stored = self._reservations.get(reservation.reservation_id)
                if stored is None:
                    raise KeyError(f"unknown reservation {reservation.reservation_id}")
                unique.setdefault(stored.reservation_id, stored)
            for stored in unique.values():
                if stored.status is not ReservationStatus.RESERVED:
                    continue
                for window in stored.windows:
                    self._counters[self._counter_key(stored, window)].reserved -= stored.amount
                self._reservations[stored.reservation_id] = stored.model_copy(
                    update={"status": ReservationStatus.RELEASED}
                )
                self._gateway_expirations.pop(stored.reservation_id, None)
            return tuple(
                self._reservations[reservation.reservation_id] for reservation in reservations
            )

    def expired_gateway_reservations(
        self,
        *,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        now = datetime.now(UTC)
        with self._lock:
            return tuple(
                self._reservations[reservation_id]
                for reservation_id, expires_at in self._gateway_expirations.items()
                if expires_at <= now
                and self._reservations[reservation_id].status is ReservationStatus.RESERVED
            )[:limit]

    def snapshots(self, reservation: CostReservation) -> tuple[BudgetSnapshot, ...]:
        with self._lock:
            result = []
            for window in reservation.windows:
                counter = self._counters.get(
                    self._counter_key(reservation, window),
                    _Counter(limit=window.limit),
                )
                result.append(
                    BudgetSnapshot(
                        scope=window.scope,
                        subject_ref=window.subject_ref or reservation.subject_ref,
                        window_key=window.key,
                        limit=counter.limit,
                        reserved=counter.reserved,
                        spent=counter.spent,
                    )
                )
            return tuple(result)

    def bind_runtime_session(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        timeout: timedelta,
    ) -> None:
        if not resource_arn or not session_id:
            raise ValueError("Runtime correlation requires resource ARN and session ID")
        if timeout <= timedelta(0):
            raise ValueError("Runtime correlation timeout must be positive")
        with self._lock:
            key = (resource_arn, session_id)
            session = self._runtime_sessions.setdefault(key, _RuntimeSession(timeout=timeout))
            if reservation.reservation_id in session.reservations:
                return
            session.reservations[reservation.reservation_id] = reservation
            session.active_reservation_ids.add(reservation.reservation_id)
            session.timeout = max(session.timeout, timeout)
            session.expires_at = None
            session.status = "active"

    def complete_runtime_session_interaction(
        self,
        reservation: CostReservation,
        *,
        resource_arn: str,
        session_id: str,
        completed_at: datetime,
    ) -> None:
        if completed_at.tzinfo is None:
            raise ValueError("Runtime interaction completion must be timezone-aware")
        with self._lock:
            session = self._runtime_sessions.get((resource_arn, session_id))
            if session is None or reservation.reservation_id not in session.reservations:
                raise KeyError("unknown Runtime interaction correlation")
            session.active_reservation_ids.discard(reservation.reservation_id)
            if session.active_reservation_ids:
                session.status = "active"
                session.expires_at = None
                return
            session.status = "pending"
            session.expires_at = completed_at + session.timeout

    def reconcile_runtime_session(
        self,
        *,
        resource_arn: str,
        session_id: str,
        actual_amount: Decimal,
        observed_at: datetime,
        observation_ref: str | None = None,
    ) -> CostReservation | None:
        actual = Decimal(str(actual_amount))
        if actual < 0 or not actual.is_finite():
            raise ValueError("actual amount must be finite and non-negative")
        if observed_at.tzinfo is None:
            raise ValueError("Runtime usage observation must be timezone-aware")
        with self._lock:
            session = self._runtime_sessions.get((resource_arn, session_id))
            if session is None:
                return None
            if observation_ref and observation_ref in session.observation_refs:
                return None
            if observation_ref:
                session.observation_refs.add(observation_ref)
            session.observed_amount += actual
            if session.active_reservation_ids:
                session.status = "active"
                session.expires_at = None
            elif session.status in {"timed-out", "reconciled"}:
                self._settle_runtime_session_locked(session, authoritative=True)
            else:
                session.status = "pending"
                session.expires_at = observed_at + session.timeout
            reservation_id = next(iter(session.reservations))
            return self._reservations[reservation_id]

    def runtime_reservation(
        self,
        *,
        resource_arn: str,
        session_id: str,
    ) -> CostReservation | None:
        with self._lock:
            session = self._runtime_sessions.get((resource_arn, session_id))
            if session is None or not session.reservations:
                return None
            reservation_id = next(iter(session.reservations))
            return self._reservations[reservation_id]

    @staticmethod
    def _distributed_actuals(
        session: _RuntimeSession,
        *,
        authoritative: bool,
    ) -> dict[str, Decimal]:
        reservations = tuple(session.reservations.values())
        if not authoritative or session.observed_amount == 0:
            return {reservation.reservation_id: reservation.amount for reservation in reservations}
        total_reserved = sum(
            (reservation.amount for reservation in reservations),
            Decimal("0"),
        )
        remaining = session.observed_amount
        result: dict[str, Decimal] = {}
        for index, reservation in enumerate(reservations):
            if index == len(reservations) - 1:
                value = remaining
            else:
                value = session.observed_amount * reservation.amount / total_reserved
                remaining -= value
            result[reservation.reservation_id] = value
        return result

    def _settle_runtime_session_locked(
        self,
        session: _RuntimeSession,
        *,
        authoritative: bool,
    ) -> tuple[CostReservation, ...]:
        committed = []
        for reservation_id, actual in self._distributed_actuals(
            session,
            authoritative=authoritative,
        ).items():
            committed.append(self._set_actual_locked(session.reservations[reservation_id], actual))
        session.status = "reconciled" if authoritative else "timed-out"
        session.expires_at = None
        return tuple(committed)

    def finalize_expired_runtime_sessions(
        self,
        *,
        now: datetime,
        limit: int = 100,
    ) -> tuple[CostReservation, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._lock:
            expired = [
                session
                for session in self._runtime_sessions.values()
                if not session.active_reservation_ids
                and session.expires_at is not None
                and session.expires_at <= now
            ][:limit]
            committed = []
            for session in expired:
                committed.extend(
                    self._settle_runtime_session_locked(
                        session,
                        authoritative=session.observed_amount > 0,
                    )
                )
            return tuple(committed)

    def put_runtime_inventory(
        self,
        attribution: AgentCoreAttribution,
        *,
        rates: Mapping[str, Decimal] | None = None,
        rate_card_version: str | None = None,
    ) -> None:
        del rates, rate_card_version
        if not attribution.runtime_arn:
            raise ValueError("Runtime inventory requires a resource ARN")
        with self._lock:
            self._runtime_inventory[attribution.runtime_arn] = attribution

    def runtime_inventory(self, resource_arn: str) -> AgentCoreAttribution | None:
        with self._lock:
            return self._runtime_inventory.get(resource_arn)
