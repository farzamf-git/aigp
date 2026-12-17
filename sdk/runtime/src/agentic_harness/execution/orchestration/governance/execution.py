"""Shared enforcement pipeline used by every execution adapter."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationPlan,
    Step,
    StepExecutionContext,
)
from agentic_harness.execution.orchestration.evidence import (
    classify_failure,
    default_mast_mode,
    emit,
)
from agentic_harness.execution.orchestration.evidence.events import OrchestrationEventHook
from agentic_harness.execution.orchestration.governance.limits import (
    ExecutionLimitExceeded,
    ExecutionLimitGuard,
    ExecutionUsageProvider,
)
from agentic_harness.execution.orchestration.profiles import ExecutionProfile, StandaloneProfile


@runtime_checkable
class StepAuthorizer(Protocol):
    def __call__(self, step_id: str, context: StepExecutionContext | None) -> None: ...


class GovernedExecution:
    """Apply one profile consistently around local or framework execution."""

    def __init__(
        self,
        plan: OrchestrationPlan,
        *,
        profile: ExecutionProfile | None,
        authorize_step: StepAuthorizer | None,
        context: StepExecutionContext | None,
        on_event: OrchestrationEventHook,
        usage_provider: ExecutionUsageProvider | None = None,
        limit_guard: ExecutionLimitGuard | None = None,
    ) -> None:
        self.plan = plan
        self.profile = profile or StandaloneProfile()
        self.authorize_step = authorize_step
        self.context = context
        self.on_event = on_event
        self.limits = limit_guard or ExecutionLimitGuard(
            plan.execution_limits,
            usage_provider=usage_provider,
        )
        self.profile.validate_plan(plan)

    def before(self, step: Step) -> None:
        """Fail before dispatch; compatibility authorization remains supported."""

        try:
            self.limits.before_step(step)
        except ExecutionLimitExceeded as error:
            self.profile.on_failure(step, self.context, "budget_exhausted")
            self.event(
                "orchestration.limit",
                status="denied",
                step_id=step.id,
                dimension=error.dimension,
                **self.limits.snapshot(),
            )
            raise
        if self.authorize_step is not None:
            self.authorize_step(step.id, self.context)
        self.profile.before_step(step, self.context)

    def begin_iteration(self, *, progress_marker: object) -> None:
        """Account for a bounded loop/planner iteration."""

        try:
            self.limits.begin_iteration(progress_marker=progress_marker)
        except ExecutionLimitExceeded as error:
            self.event(
                "orchestration.limit",
                status="denied",
                dimension=error.dimension,
                **self.limits.snapshot(),
            )
            raise
        self.event(
            "orchestration.iteration",
            status="started",
            **self.limits.snapshot(),
        )

    def after(self, step: Step) -> None:
        self.profile.after_step(step, self.context)

    def failed(self, step: Step, error: BaseException) -> dict[str, str]:
        failure = classify_failure(error)
        self.profile.on_failure(step, self.context, failure.value)
        evidence = {"failure_class": failure.value}
        mast_mode = default_mast_mode(failure)
        if mast_mode is not None:
            evidence["mast_category"] = mast_mode.category.value
            evidence["mast_failure_mode"] = mast_mode.value
        return evidence

    def event(self, event: str, **fields) -> None:
        emit(self.on_event, event, self.context, **fields)

    def limit_evidence(self) -> dict[str, int | float | str]:
        """Return the current content-free execution-limit projection."""

        self.limits.check()
        return self.limits.snapshot()
