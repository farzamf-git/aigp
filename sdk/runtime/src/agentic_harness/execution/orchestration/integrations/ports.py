"""Ports that connect orchestration boundaries to owning AIGP capabilities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationPlan,
    Step,
    StepExecutionContext,
)


@runtime_checkable
class OrchestrationControl(Protocol):
    """One externally owned control invoked at orchestration boundaries."""

    name: str

    def validate_plan(self, plan: OrchestrationPlan) -> None: ...

    def before_step(self, step: Step, context: StepExecutionContext | None) -> None: ...

    def after_step(self, step: Step, context: StepExecutionContext | None) -> None: ...

    def on_failure(
        self,
        step: Step,
        context: StepExecutionContext | None,
        failure_class: str,
    ) -> None: ...


ControlHook = Callable[[Step, StepExecutionContext | None], None]
FailureHook = Callable[[Step, StepExecutionContext | None, str], None]


def _noop_step(_step: Step, _context: StepExecutionContext | None) -> None:
    return None


def _noop_failure(
    _step: Step,
    _context: StepExecutionContext | None,
    _failure_class: str,
) -> None:
    return None


def _noop_plan(_plan: OrchestrationPlan) -> None:
    return None


@dataclass(frozen=True, slots=True)
class ControlAdapter:
    """Small adapter for an Identity/Policy/etc. integration owned elsewhere."""

    name: str
    before: ControlHook = _noop_step
    after: ControlHook = _noop_step
    failure: FailureHook = _noop_failure
    plan_validator: Callable[[OrchestrationPlan], None] = _noop_plan

    def validate_plan(self, plan: OrchestrationPlan) -> None:
        self.plan_validator(plan)

    def before_step(self, step: Step, context: StepExecutionContext | None) -> None:
        self.before(step, context)

    def after_step(self, step: Step, context: StepExecutionContext | None) -> None:
        self.after(step, context)

    def on_failure(
        self,
        step: Step,
        context: StepExecutionContext | None,
        failure_class: str,
    ) -> None:
        self.failure(step, context, failure_class)
