"""Capability-owned checks at the deployment mutation boundary."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness_delivery.deployment.contracts import PlanStep
from agentic_harness_delivery.deployment.integrations.ports import AuthorizationContext


@runtime_checkable
class StepPreflightPort(Protocol):
    """A composed adapter declares and checks its exact capability requirements."""

    @property
    def check_ids(self) -> frozenset[str]: ...

    def check(self, step: PlanStep, context: AuthorizationContext) -> None: ...


__all__ = ["StepPreflightPort"]
