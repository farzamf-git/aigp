"""Durable fleet-level routing resilience contracts.

The process-local circuit breaker remains the fast automatic protection
mechanism. These contracts describe bounded operator overrides and snapshots
that can be shared across a fleet without exposing mutable process memory.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Protocol

from pydantic import Field, model_validator

from agentic_harness.control_plane.routing.resilience.circuit_breaker import BreakerState
from agentic_harness.shared.contracts import ImmutableSchema


class AvailabilityAction(StrEnum):
    DRAIN = "drain"
    DISABLE = "disable"
    PROBE = "probe"
    RESTORE = "restore"
    # Caps the routing scope's use-case budget until it expires; it blocks no target (the ledger refuses the hold).
    CAP_BUDGET = "cap_budget"


# The one target a budget cap record names, so a cap never shares a record with a Pause ("*") or a tool.
BUDGET_TARGET = "budget:use_case"
# A cap's limit, in BudgetRule.limit_usd's bounds (no budget is 0); defined once for the record and the request.
BudgetLimitUsd = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]


class BreakerSnapshot(ImmutableSchema):
    target_ref: str = Field(min_length=1, max_length=512)
    routing_scope: str = Field(min_length=1, max_length=512)
    state: BreakerState
    failure_count: int = Field(ge=0)
    opened_at: datetime | None = None
    retry_at: datetime | None = None
    source_instance_ref: str = Field(min_length=1, max_length=512)
    observed_at: datetime


class TargetAvailabilityOverride(ImmutableSchema):
    override_ref: str = Field(min_length=1, max_length=512)
    target_ref: str = Field(min_length=1, max_length=512)
    routing_scope: str = Field(min_length=1, max_length=512)
    action: AvailabilityAction
    reason_code: str = Field(min_length=1, max_length=128)
    expires_at: datetime
    version: int = Field(ge=1)
    requested_by_ref: str = Field(min_length=1, max_length=512)
    authorization_decision_ref: str = Field(min_length=1, max_length=512)
    created_at: datetime
    # CAP_BUDGET only: the use-case limit while the cap is live (BudgetRule.limit_usd's bounds; never loosens one).
    # Not serialized when null, so a record without a cap reads the same as before the field (v1 readers forbid it).
    budget_limit_usd: BudgetLimitUsd | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def expiry_is_after_creation(self) -> TargetAvailabilityOverride:
        if self.expires_at <= self.created_at:
            raise ValueError("availability override must expire after it is created")
        if (self.action is AvailabilityAction.CAP_BUDGET) != (self.budget_limit_usd is not None):
            raise ValueError("a budget cap carries a limit; no other action does")
        capped = self.action is AvailabilityAction.CAP_BUDGET
        if (
            capped != (self.target_ref == BUDGET_TARGET)
            and self.action is not AvailabilityAction.RESTORE
        ):
            raise ValueError(
                f"a budget cap names {BUDGET_TARGET}, which only a cap or its restore names"
            )
        return self


_BLOCKING_ACTIONS = frozenset({AvailabilityAction.DISABLE, AvailabilityAction.DRAIN})


def blocking_overrides(
    overrides: tuple[TargetAvailabilityOverride, ...],
    *,
    routing_scope: str,
    target_refs: frozenset[str],
    observed_at: datetime,
) -> tuple[TargetAvailabilityOverride, ...]:
    """Active disable or drain overrides that must deny before any routing claim."""

    return tuple(
        item
        for item in overrides
        if item.routing_scope == routing_scope
        and item.target_ref in target_refs
        and item.action in _BLOCKING_ACTIONS
        and item.created_at <= observed_at < item.expires_at
    )


def budget_caps(
    overrides: tuple[TargetAvailabilityOverride, ...],
    *,
    routing_scope: str,
    observed_at: datetime,
) -> tuple[TargetAvailabilityOverride, ...]:
    """Live budget caps of a routing scope; an expired or restored cap holds nothing."""

    return tuple(
        item
        for item in overrides
        if item.routing_scope == routing_scope
        and item.action is AvailabilityAction.CAP_BUDGET
        and item.created_at <= observed_at < item.expires_at
    )


class BreakerSnapshotSink(Protocol):
    def publish(self, snapshot: BreakerSnapshot) -> None: ...


class BreakerFleetReader(Protocol):
    def snapshots(
        self,
        *,
        routing_scope: str,
        target_ref: str | None = None,
    ) -> tuple[BreakerSnapshot, ...]: ...


class TargetAvailabilityOverrideStore(Protocol):
    def put(
        self,
        override: TargetAvailabilityOverride,
        *,
        expected_version: int | None,
    ) -> TargetAvailabilityOverride: ...

    def active(
        self,
        *,
        routing_scope: str,
        target_ref: str | None = None,
        observed_at: datetime,
    ) -> tuple[TargetAvailabilityOverride, ...]: ...


class RecoveryProbePort(Protocol):
    def probe(self, override: TargetAvailabilityOverride) -> BreakerSnapshot: ...


__all__ = [
    "BUDGET_TARGET",
    "AvailabilityAction",
    "BudgetLimitUsd",
    "BreakerFleetReader",
    "BreakerSnapshot",
    "BreakerSnapshotSink",
    "RecoveryProbePort",
    "TargetAvailabilityOverride",
    "TargetAvailabilityOverrideStore",
    "blocking_overrides",
    "budget_caps",
]
