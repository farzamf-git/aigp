"""Public producer adapters for Durable, Evaluation, FinOps, and CloudTrail."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agentic_harness.governance.health.contracts import (
    ComponentRef,
    HealthFacet,
    HealthProducerKind,
    HealthSignal,
    HealthStatus,
)


def durable_signal(
    component: ComponentRef,
    *,
    ready: bool,
    backlog: int,
    facet: HealthFacet = HealthFacet.DURABILITY,
    draining: bool = False,
    source: str = "durable",
    ttl_seconds: int = 180,
    observed_at: datetime | None = None,
) -> HealthSignal:
    """Translate worker polling/backlog state without importing Durable."""

    if facet not in {
        HealthFacet.DURABILITY,
        HealthFacet.READINESS,
        HealthFacet.SATURATION,
    }:
        raise ValueError("durable health supports durability, readiness, or saturation")
    now = observed_at or datetime.now(UTC)
    status = (
        HealthStatus.DRAINING
        if draining
        else HealthStatus.HEALTHY
        if ready
        else HealthStatus.UNHEALTHY
    )
    return HealthSignal(
        component=component,
        facet=facet,
        status=status,
        producer_kind=HealthProducerKind.DURABLE,
        source=source,
        observed_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        reason_code=("DURABLE_DRAINING" if draining else "OK" if ready else "DURABLE_NOT_READY"),
        attributes={"backlog": max(0, int(backlog))},
    )


def finops_advisory_signal(
    component: ComponentRef,
    *,
    within_budget: bool,
    utilization_percent: float,
    source: str = "finops",
    ttl_seconds: int = 900,
    observed_at: datetime | None = None,
) -> HealthSignal:
    """Expose budget pressure as advisory health, never process liveness."""

    now = observed_at or datetime.now(UTC)
    return HealthSignal(
        component=component,
        facet=HealthFacet.FINOPS,
        status=HealthStatus.HEALTHY if within_budget else HealthStatus.DEGRADED,
        producer_kind=HealthProducerKind.FINOPS,
        source=source,
        observed_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        reason_code="OK" if within_budget else "FINOPS_BUDGET_PRESSURE",
        attributes={"utilization_percent": round(float(utilization_percent), 2)},
    )


def cloudtrail_governance_signal(
    component: ComponentRef,
    *,
    expected: bool,
    event_name: str,
    source: str = "cloudtrail",
    ttl_seconds: int = 900,
    observed_at: datetime | None = None,
) -> HealthSignal:
    """Map a pre-filtered CloudTrail control-plane event into governance health."""

    now = observed_at or datetime.now(UTC)
    return HealthSignal(
        component=component,
        facet=HealthFacet.GOVERNANCE,
        status=HealthStatus.HEALTHY if expected else HealthStatus.UNHEALTHY,
        producer_kind=HealthProducerKind.CLOUDTRAIL,
        source=source,
        observed_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        reason_code="OK" if expected else f"UNEXPECTED_{event_name.upper()}"[:128],
    )
