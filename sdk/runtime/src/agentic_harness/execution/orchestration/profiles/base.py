"""Execution profiles compose externally owned controls in a fixed order."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationPlan,
    Step,
    StepExecutionContext,
)


@runtime_checkable
class ExecutionProfile(Protocol):
    def validate_plan(self, plan: OrchestrationPlan) -> None: ...

    def before_step(self, step: Step, context: StepExecutionContext | None) -> None: ...

    def after_step(self, step: Step, context: StepExecutionContext | None) -> None: ...

    def on_failure(
        self,
        step: Step,
        context: StepExecutionContext | None,
        failure_class: str,
    ) -> None: ...
