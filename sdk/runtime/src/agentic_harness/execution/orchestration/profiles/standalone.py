"""Dependency-light profile for local tests and small applications."""

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationPlan,
    Step,
    StepExecutionContext,
)
from agentic_harness.execution.orchestration.validation import GraphValidator


class StandaloneProfile:
    """Validate topology but impose no enterprise integration requirements."""

    def validate_plan(self, plan: OrchestrationPlan) -> None:
        GraphValidator().validate(plan)

    def before_step(self, step: Step, context: StepExecutionContext | None) -> None:
        del step, context

    def after_step(self, step: Step, context: StepExecutionContext | None) -> None:
        del step, context

    def on_failure(
        self,
        step: Step,
        context: StepExecutionContext | None,
        failure_class: str,
    ) -> None:
        del step, context, failure_class
