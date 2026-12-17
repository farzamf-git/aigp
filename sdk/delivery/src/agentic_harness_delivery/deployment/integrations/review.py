"""Injected service-specific preparation and readiness ports."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from agentic_harness_delivery.deployment.contracts import PlanStep
from agentic_harness_delivery.deployment.contracts.review import (
    DeploymentTarget,
    ProviderPreview,
    ReadinessReport,
    ReadinessRequirement,
)


@runtime_checkable
class ProviderPreviewPort(Protocol):
    """Preparation may write review objects, but cannot execute infrastructure."""

    def observe_target(self) -> DeploymentTarget: ...

    def prepare(self, step: PlanStep, *, now: datetime) -> ProviderPreview: ...

    def inspect(
        self, step: PlanStep, prepared: ProviderPreview, *, now: datetime
    ) -> ProviderPreview: ...


@runtime_checkable
class ReadinessPort(Protocol):
    """Capability-owned probes; Deployment understands only bounded outcomes."""

    def check(
        self, requirement: ReadinessRequirement, target: DeploymentTarget, *, now: datetime
    ) -> ReadinessReport: ...


__all__ = ["ProviderPreviewPort", "ReadinessPort"]
