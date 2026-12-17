"""Small adapters that preserve ownership in Registry, routing, and evaluation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from agentic_harness.governance.health.contracts.models import (
    ComponentKind,
    ComponentRef,
    HealthFacet,
    HealthProducerKind,
    HealthScope,
    HealthSignal,
    HealthStatus,
)


def component_from_registry(
    record: Any,
    *,
    scope: HealthScope | None = None,
    environment: str | None = None,
) -> ComponentRef:
    """Project a Registry record into health inventory without owning discovery."""

    name = str(getattr(record, "name"))
    version = getattr(record, "version", None)
    ref = getattr(record, "ref", None) or name
    return ComponentRef(
        component_id=name,
        kind=ComponentKind.AGENT,
        scope=scope or HealthScope(environment=environment or "dev"),
        version=str(version) if version else None,
        registry_ref=str(ref),
    )


def component_from_route_target(
    target: Any,
    *,
    scope: HealthScope | None = None,
    environment: str | None = None,
) -> ComponentRef:
    """Project a governed route target into the health gate's stable inventory."""

    return ComponentRef(
        component_id=str(getattr(target, "name")),
        kind=ComponentKind.GATEWAY_TARGET,
        scope=scope
        or HealthScope(
            environment=environment or "dev",
            region=getattr(target, "region", None) or "local",
        ),
        version=str(getattr(target, "definition_version", "v1")),
        registry_ref=getattr(target, "registry_record", None),
        target_ref=getattr(target, "gateway_target_ref", None) or getattr(target, "ref", None),
    )


def evaluation_signal(
    component: ComponentRef,
    *,
    passed: bool,
    source: str,
    score: float | None = None,
    ttl_seconds: int = 3600,
    observed_at: datetime | None = None,
) -> HealthSignal:
    """Translate an evaluation result into expiring quality evidence."""

    now = observed_at or datetime.now(UTC)
    attributes = {"score": score} if score is not None else {}
    return HealthSignal(
        component=component,
        facet=HealthFacet.QUALITY,
        status=HealthStatus.HEALTHY if passed else HealthStatus.UNHEALTHY,
        producer_kind=HealthProducerKind.EVALUATION,
        source=source,
        observed_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        reason_code="EVALUATION_PASSED" if passed else "EVALUATION_FAILED",
        attributes=attributes,
    )
