"""Explicit reverse-order rollback."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness_delivery.deployment.contracts import (
    DeploymentPlan,
    LifecycleStatus,
    PlanResult,
    PlanStep,
    StepResult,
)
from agentic_harness_delivery.deployment.integrations import AuthorizationContext


@runtime_checkable
class RollbackExecutor(Protocol):
    """Host/provider rollback port."""

    def rollback(self, step: PlanStep, context: AuthorizationContext) -> tuple[str, ...]: ...


class RollbackEngine:
    """Rollback completed deployment steps in reverse plan order."""

    def __init__(self, executor: RollbackExecutor) -> None:
        self._executor = executor

    def execute(
        self,
        plan: DeploymentPlan,
        completed_step_ids: set[str],
        context: AuthorizationContext,
    ) -> PlanResult:
        results = tuple(
            StepResult(
                step_id=step.step_id,
                status=LifecycleStatus.ROLLED_BACK,
                removed=self._executor.rollback(step, context),
            )
            for step in reversed(plan.steps)
            if step.step_id in completed_step_ids
        )
        return PlanResult(plan.plan_id, LifecycleStatus.ROLLED_BACK, results)
