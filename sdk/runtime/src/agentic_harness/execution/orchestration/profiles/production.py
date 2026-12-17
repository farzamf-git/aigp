"""Fail-closed production composition of modular AIGP controls."""

from __future__ import annotations

from collections.abc import Iterable

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationPlan,
    Step,
    StepExecutionContext,
)
from agentic_harness.execution.orchestration.integrations import OrchestrationControl
from agentic_harness.execution.orchestration.validation import GraphValidator

PRODUCTION_CONTROL_ORDER = (
    "identity",
    "contracts",
    "policies",
    "registry",
    "finops",
    "caching",
    "durable",
    "observability",
    "evaluation",
    "health",
)


class ProductionProfile:
    """Require and invoke the complete enterprise AIGP control set.

    Controls remain adapters to their owning packages. This class only enforces
    presence, order, graph metadata, and invocation at step boundaries.
    """

    def __init__(
        self,
        controls: Iterable[OrchestrationControl],
        *,
        required: tuple[str, ...] = PRODUCTION_CONTROL_ORDER,
    ) -> None:
        supplied = tuple(controls)
        by_name = {control.name: control for control in supplied}
        if len(by_name) != len(supplied):
            raise ValueError("production control names must be unique")
        missing = [name for name in required if name not in by_name]
        if missing:
            raise ValueError(f"production profile is missing controls: {missing}")
        self._controls = tuple(by_name[name] for name in required)

    @property
    def control_names(self) -> tuple[str, ...]:
        return tuple(control.name for control in self._controls)

    def validate_plan(self, plan: OrchestrationPlan) -> None:
        GraphValidator(production=True).validate(plan)
        for control in self._controls:
            control.validate_plan(plan)

    def before_step(self, step: Step, context: StepExecutionContext | None) -> None:
        for control in self._controls:
            control.before_step(step, context)

    def after_step(self, step: Step, context: StepExecutionContext | None) -> None:
        for control in self._controls:
            control.after_step(step, context)

    def on_failure(
        self,
        step: Step,
        context: StepExecutionContext | None,
        failure_class: str,
    ) -> None:
        for control in self._controls:
            control.on_failure(step, context, failure_class)
