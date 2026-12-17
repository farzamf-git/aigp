"""Reservation and settlement orchestration for AgentCore Gateway."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from typing import Any, Protocol

from agentic_harness.governance.finops.contracts.models import (
    AllocationContext,
    BudgetPolicy,
    CostEstimate,
    CostReservation,
    PricingStatus,
    ReservationStatus,
    UsageEvent,
)
from agentic_harness.governance.finops.integrations.gateway.events import (
    GatewayRequest,
    GatewayResponse,
    deny,
    deny_protocol,
    event_protocol,
    parse_request,
    parse_response,
    passthrough,
)
from agentic_harness.governance.finops.integrations.gateway.usage import (
    GatewayUsage,
    parse_usage,
)
from agentic_harness.governance.finops.reservations.service import FinOpsController


class CorrelationRecord(Protocol):
    document: Mapping[str, Any]
    status: str
    expires_at: int


class CorrelationClaim(Protocol):
    acquired: bool
    record: CorrelationRecord | None
    reason: str
    lease_token: str | None


class GatewayCorrelationStore(Protocol):
    def get(self, request_id: str) -> CorrelationRecord | None: ...

    def put_if_absent(
        self,
        request_id: str,
        document: Mapping[str, Any],
        *,
        ttl_seconds: int,
    ) -> bool: ...

    def claim_settlement(
        self,
        request_id: str,
        *,
        lease_seconds: int,
    ) -> CorrelationClaim: ...

    def claim_reconciliation(
        self,
        request_id: str,
        *,
        lease_seconds: int,
    ) -> CorrelationClaim: ...

    def mark_settled(
        self,
        request_id: str,
        *,
        outcome: str,
        lease_token: str,
        settlement_ref: str | None = None,
    ) -> CorrelationRecord: ...

    def release_claim(self, request_id: str, *, lease_token: str) -> bool: ...

    def expired_unsettled(self, *, limit: int = 100) -> tuple[CorrelationRecord, ...]: ...


@dataclass(frozen=True, slots=True)
class GatewayReservationSpec:
    """One injected monetary component sharing the Gateway lifecycle."""

    name: str
    estimate: CostEstimate
    allocation: AllocationContext
    policy: BudgetPolicy


@dataclass(frozen=True, slots=True)
class GatewayAdmission:
    """Consumer-owned admission plan for one trusted request."""

    reservations: tuple[GatewayReservationSpec, ...]
    metadata: dict[str, Any] = field(default_factory=dict)
    require_priced: bool = True
    # Ledger join keys put on every reservation item: the conversation (policy session) and the trace.
    session_id: str | None = None
    trace_id: str | None = None
    # A deliberate new attempt of the same request gets new holds; a retry keeps 0 (T6, EXE-9 H2/H3).
    attempt_seq: int = 0


class GatewaySettlementOutcome(StrEnum):
    SUCCESS = "success"
    PRE_DISPATCH = "pre_dispatch"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GatewayReconciliationResult:
    scanned: int
    settled: int
    skipped: int
    failed: int


AdmissionPlanner = Callable[[GatewayRequest], GatewayAdmission]
UsagePlanner = Callable[
    [Mapping[str, Any], GatewayResponse, GatewayUsage, tuple[CostReservation, ...]],
    tuple[UsageEvent, ...],
]
OutcomeClassifier = Callable[[GatewayResponse], GatewaySettlementOutcome]
EventHook = Callable[[str, Mapping[str, Any]], None]


def _request_digest(request: GatewayRequest) -> str:
    """Bind retries to the admitted input without persisting request content."""

    return hashlib.sha256(
        json.dumps(
            {
                "protocol": request.protocol,
                "body": request.body,
                "headers": request.headers,
                "path": request.path,
                "method": request.method,
                "target_id": request.target_id,
                "target_name": request.target_name,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _default_outcome(response: GatewayResponse) -> GatewaySettlementOutcome:
    return (
        GatewaySettlementOutcome.SUCCESS
        if response.status_code < 400
        else GatewaySettlementOutcome.UNKNOWN
    )


class GatewayFinOpsInterceptor:
    """Framework-neutral request reserve and response settlement coordinator."""

    def __init__(
        self,
        controller: FinOpsController,
        correlation: GatewayCorrelationStore,
        *,
        admission_planner: AdmissionPlanner,
        usage_planner: UsagePlanner,
        outcome_classifier: OutcomeClassifier = _default_outcome,
        correlation_ttl_seconds: int = 900,
        settlement_lease_seconds: int = 30,
        event_hook: EventHook | None = None,
        release_on_denial: bool = False,
    ) -> None:
        if correlation_ttl_seconds <= 0 or settlement_lease_seconds <= 0:
            raise ValueError("Gateway correlation TTL and lease must be positive")
        if settlement_lease_seconds >= correlation_ttl_seconds:
            # T7: a lease outliving the correlation lets the reconciler and a slow response race.
            raise ValueError("Gateway settlement lease must be shorter than the correlation TTL")
        self._controller = controller
        self._correlation = correlation
        self._admission_planner = admission_planner
        self._usage_planner = usage_planner
        self._outcome_classifier = outcome_classifier
        self._ttl = correlation_ttl_seconds
        self._lease = settlement_lease_seconds
        self._event_hook = event_hook or (lambda _name, _fields: None)
        # Only a host that claims the request ID exclusively before admission may set this.
        self._release_on_denial = release_on_denial

    def request(self, event: Mapping[str, Any], lambda_context: Any = None) -> dict[str, Any]:
        request = parse_request(event, lambda_context)
        request_digest = _request_digest(request)
        existing = self._correlation.get(request.request_id)
        if existing is not None:
            if existing.document.get("request_digest") != request_digest:
                return deny(
                    request,
                    reason="request_id_reused_with_different_input",
                    status_code=409,
                    error_code="CORRELATION_CONFLICT",
                )
            if existing.expires_at <= int(time.time()):
                return deny(
                    request,
                    reason="request_correlation_expired",
                    status_code=409,
                    error_code="CORRELATION_CLOSED",
                )
            if existing.status != "reserved":
                return deny(
                    request,
                    reason="request_already_dispatched_or_settled",
                    status_code=409,
                    error_code="CORRELATION_CLOSED",
                )
            self._event_hook(
                "finops.gateway.request_replayed",
                {"request_id": request.request_id},
            )
            return passthrough(request.protocol, event=event)
        admission = self._admission_planner(request)
        if not admission.reservations:
            raise ValueError("Gateway admission must contain at least one reservation")
        if type(admission.attempt_seq) is not int or admission.attempt_seq < 0:
            raise ValueError("Gateway admission attempt_seq must be a non-negative integer")
        if admission.require_priced and any(
            spec.estimate.pricing_status is not PricingStatus.PRICED
            for spec in admission.reservations
        ):
            return deny(
                request,
                reason="model_or_target_not_priced",
                status_code=400,
                error_code="UNPRICED_TARGET",
            )

        reservations: list[CostReservation] = []
        try:
            for index, spec in enumerate(admission.reservations):
                key = f"{request.request_id}:{index}:{spec.name}"
                if admission.attempt_seq:  # attempt 0 keeps the original deterministic IDs
                    key += f":{admission.attempt_seq}"
                reservation_id = "gateway-" + hashlib.sha256(key.encode()).hexdigest()
                decision = self._controller.begin(
                    estimate=spec.estimate,
                    allocation=spec.allocation,
                    policy=spec.policy,
                    reservation_id=reservation_id,
                    reservation_timeout=timedelta(seconds=self._ttl),
                    correlation_ref=request.request_id,
                    session_id=admission.session_id,
                    trace_id=admission.trace_id,
                )
                if not decision.allowed or decision.reservation is None:
                    self._event_hook(
                        "finops.gateway.denied",
                        {"request_id": request.request_id, "component": spec.name},
                    )
                    if self._release_on_denial and reservations:
                        self._controller.release_many(tuple(reservations))
                    return deny(request, reason=decision.reason)
                if decision.reservation.status is not ReservationStatus.RESERVED:
                    return deny(
                        request,
                        reason="reservation_already_closed",
                        status_code=409,
                        error_code="CORRELATION_CLOSED",
                    )
                reservations.append(decision.reservation)
        except Exception:
            # Deterministic reservations can be shared by concurrent retries.
            # Leave uncertain holds for bounded conservative reconciliation;
            # releasing here could unreserve a concurrently admitted request.
            raise

        document = {
            "schema_version": 2,
            "protocol": request.protocol,
            "request_id": request.request_id,
            "request_digest": request_digest,
            "metadata": admission.metadata,
            "reservations": [
                reservation.model_dump(mode="json") for reservation in reservations
            ],
        }
        try:
            inserted = self._correlation.put_if_absent(
                request.request_id,
                document,
                ttl_seconds=self._ttl,
            )
        except Exception:
            # A lost write response can follow a successful durable write.
            # Never release its money before proving dispatch did not occur.
            raise
        if not inserted:
            existing = self._correlation.get(request.request_id)
            if (
                existing is None
                or existing.document.get("request_digest") != request_digest
                or existing.status != "reserved"
                or existing.expires_at <= int(time.time())
            ):
                return deny(
                    request,
                    reason="correlation_write_conflict",
                    status_code=409,
                    error_code="CORRELATION_CONFLICT",
                )
            self._event_hook(
                "finops.gateway.request_replayed",
                {"request_id": request.request_id},
            )
        return passthrough(request.protocol, event=event)

    def response(self, event: Mapping[str, Any], lambda_context: Any = None) -> dict[str, Any]:
        response = parse_response(event, lambda_context)
        claim = self._correlation.claim_settlement(
            response.request_id,
            lease_seconds=self._lease,
        )
        if not claim.acquired:
            if claim.reason == "expired":
                # G-6: a response after the correlation expired settles conservatively
                # now, like the reconciler would, so the answer is not lost.
                self._settle_expired(response.request_id)
            self._event_hook(
                "finops.gateway.settlement_skipped",
                {"request_id": response.request_id, "reason": claim.reason},
            )
            return passthrough(response.protocol, event=event, response=True)
        if claim.record is None:
            raise RuntimeError("acquired Gateway settlement claim has no record")
        if claim.lease_token is None:
            raise RuntimeError("acquired Gateway settlement claim has no lease token")

        try:
            document = claim.record.document
            reservations = tuple(
                CostReservation.model_validate(item)
                for item in document.get("reservations", ())
            )
            if not reservations:
                raise ValueError("Gateway correlation has no reservations")
            outcome = self._outcome_classifier(response)
            settlement_ref = None
            if outcome is GatewaySettlementOutcome.PRE_DISPATCH:
                self._controller.release_many(reservations)
            elif outcome is GatewaySettlementOutcome.UNKNOWN:
                for reservation in reservations:
                    self._controller.settle_conservative(reservation)
            else:
                usage = parse_usage(response)
                events = self._usage_planner(document, response, usage, reservations)
                if len(events) != len(reservations):
                    raise ValueError("usage planner must return one event per reservation")
                for reservation, usage_event in zip(reservations, events, strict=True):
                    self._controller.complete(reservation, usage_event)
                settlement_ref = events[0].event_id if events else None
            self._correlation.mark_settled(
                response.request_id,
                outcome=outcome.value,
                lease_token=claim.lease_token,
                settlement_ref=settlement_ref,
            )
            self._event_hook(
                "finops.gateway.settled",
                {"request_id": response.request_id, "outcome": outcome.value},
            )
        except Exception:
            self._correlation.release_claim(
                response.request_id,
                lease_token=claim.lease_token,
            )
            raise
        return passthrough(response.protocol, event=event, response=True)

    def _settle_expired(self, request_id: str) -> bool:
        """Settle one expired correlation conservatively; False when another worker holds it."""

        claim = self._correlation.claim_reconciliation(request_id, lease_seconds=self._lease)
        if not claim.acquired:
            return False
        try:
            if claim.record is None:
                raise RuntimeError("acquired Gateway reconciliation claim has no record")
            if claim.lease_token is None:
                raise RuntimeError("acquired Gateway reconciliation claim has no lease token")
            reservations = tuple(
                CostReservation.model_validate(item)
                for item in claim.record.document.get("reservations", ())
            )
            if not reservations:
                raise ValueError("Gateway correlation has no reservations")
            for reservation in reservations:
                self._controller.settle_conservative(reservation)
            self._correlation.mark_settled(
                request_id,
                outcome="reconciled-conservative",
                lease_token=claim.lease_token,
            )
        except Exception:
            if claim.lease_token is not None:
                self._correlation.release_claim(request_id, lease_token=claim.lease_token)
            raise
        self._event_hook("finops.gateway.reconciled", {"request_id": request_id})
        return True

    def reconcile_expired(self, *, limit: int = 100) -> GatewayReconciliationResult:
        """Conservatively settle expired request contexts under a durable lease."""

        records = self._correlation.expired_unsettled(limit=limit)
        settled = skipped = failed = 0
        for record in records:
            try:
                if self._settle_expired(record.request_id):
                    settled += 1
                else:
                    skipped += 1
            except Exception:
                failed += 1
                self._event_hook(
                    "finops.gateway.reconciliation_failed",
                    {"request_id": record.request_id},
                )
        orphan_scanned = 0
        remaining = max(0, limit - len(records))
        if remaining:
            for reservation in self._controller.expired_gateway_reservations(
                limit=remaining
            ):
                orphan_scanned += 1
                scanned_id = reservation.reservation_id
                try:
                    self._controller.settle_conservative(reservation)
                    settled += 1
                    self._event_hook(
                        "finops.gateway.orphan_reconciled",
                        {"reservation_id": scanned_id},
                    )
                except Exception:
                    failed += 1
                    self._event_hook(
                        "finops.gateway.orphan_reconciliation_failed",
                        {"reservation_id": scanned_id},
                    )
        return GatewayReconciliationResult(
            scanned=len(records) + orphan_scanned,
            settled=settled,
            skipped=skipped,
            failed=failed,
        )


def build_request_interceptor(interceptor: GatewayFinOpsInterceptor):
    """Return a fail-closed request Lambda handler."""

    def handler(event: Mapping[str, Any], lambda_context: Any = None) -> dict[str, Any]:
        try:
            return interceptor.request(event, lambda_context)
        except Exception:
            try:
                request = parse_request(event, lambda_context)
            except Exception:
                return deny_protocol(
                    event_protocol(event),
                    reason="finops_interceptor_failed",
                    status_code=503,
                    error_code="FINOPS_UNAVAILABLE",
                )
            return deny(
                request,
                reason="finops_interceptor_failed",
                status_code=503,
                error_code="FINOPS_UNAVAILABLE",
            )

    return handler


def build_response_interceptor(interceptor: GatewayFinOpsInterceptor):
    """Return a response-preserving Lambda handler.

    Settlement faults leave the reservation pending for reconciliation; they
    do not replace a successful provider response with a financial-system error.
    """

    def handler(event: Mapping[str, Any], lambda_context: Any = None) -> dict[str, Any]:
        try:
            return interceptor.response(event, lambda_context)
        except Exception:
            return passthrough(event_protocol(event), event=event, response=True)

    return handler
