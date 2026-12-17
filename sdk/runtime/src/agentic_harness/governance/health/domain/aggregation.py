"""Deterministic freshness and aggregate-state calculation."""

from __future__ import annotations

from datetime import UTC, datetime

from agentic_harness.governance.health.contracts.models import (
    ComponentRef,
    HealthFacet,
    HealthPolicy,
    HealthSignal,
    HealthSnapshot,
    HealthStatus,
)

_SEVERITY = {
    HealthStatus.HEALTHY: 0,
    HealthStatus.BUSY: 1,
    HealthStatus.DEGRADED: 2,
    HealthStatus.DRAINING: 3,
    HealthStatus.UNKNOWN: 4,
    HealthStatus.UNHEALTHY: 5,
}


def _worst(statuses: list[HealthStatus]) -> HealthStatus:
    return max(statuses, key=_SEVERITY.__getitem__) if statuses else HealthStatus.UNKNOWN


def _boolean(status: HealthStatus | None, *, facet: HealthFacet) -> bool | None:
    if status is None or status is HealthStatus.UNKNOWN:
        return None
    if status is HealthStatus.UNHEALTHY:
        return False
    if status is HealthStatus.DRAINING:
        return facet is HealthFacet.LIVENESS
    return True


def _serving_status(statuses: list[HealthStatus]) -> HealthStatus:
    """Aggregate required serving facets without advisory contamination."""

    if any(status is HealthStatus.UNHEALTHY for status in statuses):
        return HealthStatus.UNHEALTHY
    if any(status is HealthStatus.UNKNOWN for status in statuses):
        return HealthStatus.UNKNOWN
    if any(status is HealthStatus.DRAINING for status in statuses):
        return HealthStatus.DRAINING
    if any(status is HealthStatus.DEGRADED for status in statuses):
        return HealthStatus.DEGRADED
    if any(status is HealthStatus.BUSY for status in statuses):
        return HealthStatus.BUSY
    return HealthStatus.HEALTHY


def aggregate_health(
    component: ComponentRef,
    signals: list[HealthSignal] | tuple[HealthSignal, ...],
    *,
    policy: HealthPolicy | None = None,
    now: datetime | None = None,
) -> HealthSnapshot:
    """Aggregate latest per-source signals without treating telemetry loss as healthy."""

    policy = policy or HealthPolicy()
    now = now or datetime.now(UTC)
    latest: dict[tuple[HealthFacet, str], HealthSignal] = {}
    for signal in signals:
        if signal.component.key != component.key:
            continue
        key = (signal.facet, signal.source)
        previous = latest.get(key)
        if previous is None or signal.observed_at > previous.observed_at:
            latest[key] = signal

    fresh: list[HealthSignal] = []
    stale_facets: set[HealthFacet] = set()
    for signal in latest.values():
        if signal.is_stale(now):
            stale_facets.add(signal.facet)
        else:
            fresh.append(signal)

    facet_statuses: dict[HealthFacet, HealthStatus] = {}
    for facet in HealthFacet:
        values = [signal.status for signal in fresh if signal.facet is facet]
        if values:
            facet_statuses[facet] = _worst(values)
        elif facet in stale_facets:
            facet_statuses[facet] = (
                HealthStatus.UNHEALTHY
                if facet is HealthFacet.LIVENESS and policy.stale_liveness_is_unhealthy
                else HealthStatus.UNKNOWN
            )

    liveness = facet_statuses.get(HealthFacet.LIVENESS)
    readiness = facet_statuses.get(HealthFacet.READINESS)
    reachability = facet_statuses.get(HealthFacet.REACHABILITY)
    quality = facet_statuses.get(HealthFacet.QUALITY)

    critical = [facet_statuses.get(facet, HealthStatus.UNKNOWN) for facet in policy.critical_facets]
    serving = _serving_status(critical)
    advisory_values = [
        status for facet, status in facet_statuses.items() if facet not in policy.critical_facets
    ]
    advisory = _worst(advisory_values) if advisory_values else None
    if serving in {
        HealthStatus.UNHEALTHY,
        HealthStatus.UNKNOWN,
        HealthStatus.DRAINING,
    }:
        aggregate = serving
    elif serving is HealthStatus.DEGRADED:
        aggregate = HealthStatus.DEGRADED
    elif any(
        status in {HealthStatus.UNHEALTHY, HealthStatus.UNKNOWN}
        for status in advisory_values
    ):
        aggregate = HealthStatus.DEGRADED
    elif any(status is HealthStatus.DRAINING for status in advisory_values):
        aggregate = HealthStatus.DEGRADED
    elif any(status is HealthStatus.DEGRADED for status in advisory_values):
        aggregate = HealthStatus.DEGRADED
    elif serving is HealthStatus.BUSY or any(
        status is HealthStatus.BUSY for status in advisory_values
    ):
        aggregate = HealthStatus.BUSY
    else:
        aggregate = HealthStatus.HEALTHY

    observed_at = max((signal.observed_at for signal in latest.values()), default=now)
    expiries = [signal.expires_at for signal in fresh]
    reasons = tuple(
        dict.fromkeys(
            signal.reason_code
            for signal in sorted(latest.values(), key=lambda item: item.observed_at)
            if signal.status is not HealthStatus.HEALTHY or signal.reason_code != "OK"
        )
    )
    return HealthSnapshot(
        component=component,
        status=aggregate,
        serving_status=serving,
        advisory_status=advisory,
        alive=_boolean(liveness, facet=HealthFacet.LIVENESS),
        ready=_boolean(readiness, facet=HealthFacet.READINESS),
        reachable=_boolean(reachability, facet=HealthFacet.REACHABILITY),
        functional=_boolean(quality, facet=HealthFacet.QUALITY),
        observed_at=observed_at,
        expires_at=min(expiries) if expiries else None,
        facets=facet_statuses,
        reason_codes=reasons,
        stale_facets=tuple(sorted(stale_facets, key=str)),
        evidence=tuple(sorted(latest.values(), key=lambda item: (item.facet, item.source))),
    )
