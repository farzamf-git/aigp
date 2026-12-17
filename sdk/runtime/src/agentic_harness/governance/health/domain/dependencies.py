"""Dependency-aware DAG composition without owning component discovery."""

from __future__ import annotations

from agentic_harness.governance.health.contracts.models import (
    DependencyCriticality,
    HealthSnapshot,
    HealthStatus,
)


def apply_dependency_health(
    snapshot: HealthSnapshot,
    dependencies: dict[str, tuple[DependencyCriticality, HealthSnapshot]],
) -> HealthSnapshot:
    """Compose one component with already-resolved dependency snapshots."""

    if not dependencies:
        return snapshot
    statuses = {
        key: value.effective_serving_status
        for key, (_criticality, value) in dependencies.items()
    }
    critical = [
        dependency.effective_serving_status
        for criticality, dependency in dependencies.values()
        if criticality is DependencyCriticality.CRITICAL
    ]
    optional = [
        dependency.effective_serving_status
        for criticality, dependency in dependencies.values()
        if criticality is DependencyCriticality.OPTIONAL
    ]
    unavailable = {
        HealthStatus.UNHEALTHY,
        HealthStatus.UNKNOWN,
        HealthStatus.DRAINING,
    }
    status = snapshot.status
    serving_status = snapshot.effective_serving_status
    advisory_status = snapshot.advisory_status
    reasons = list(snapshot.reason_codes)
    if any(item in unavailable for item in critical):
        status = HealthStatus.UNHEALTHY
        serving_status = HealthStatus.UNHEALTHY
        reasons.append("CRITICAL_DEPENDENCY_UNAVAILABLE")
    elif any(item in unavailable for item in optional):
        if status in {HealthStatus.HEALTHY, HealthStatus.BUSY}:
            status = HealthStatus.DEGRADED
        advisory_status = HealthStatus.DEGRADED
        reasons.append("OPTIONAL_DEPENDENCY_UNAVAILABLE")
    return snapshot.model_copy(
        update={
            "status": status,
            "serving_status": serving_status,
            "advisory_status": advisory_status,
            "ready": (
                False
                if serving_status in {HealthStatus.UNHEALTHY, HealthStatus.DRAINING}
                else snapshot.ready
            ),
            "dependency_statuses": statuses,
            "reason_codes": tuple(dict.fromkeys(reasons)),
        }
    )
