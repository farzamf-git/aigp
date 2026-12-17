"""Governed adapter boundary for Strands Graph/Workflow/Swarm execution.

No Strands dependency is imported here. A host adapter translates the immutable
plan into its installed Strands version and calls ``invoke_step`` for each node,
so AIGP controls remain outside framework internals.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationOutcome,
    OrchestrationPlan,
    StepExecutionContext,
    TerminalReason,
)
from agentic_harness.execution.orchestration.engines.protocols import PhaseRunner
from agentic_harness.execution.orchestration.evidence import OrchestrationEventHook, noop_event
from agentic_harness.execution.orchestration.governance import (
    ExecutionUsageProvider,
    GovernedExecution,
)
from agentic_harness.execution.orchestration.profiles import ExecutionProfile

StepInvoker = Callable[[str], Awaitable[None]]


@runtime_checkable
class StrandsRuntimeAdapter(Protocol):
    """Host-owned translation to the installed Strands execution API."""

    async def execute(
        self,
        plan: OrchestrationPlan,
        invoke_step: StepInvoker,
    ) -> tuple[str, ...]: ...


class StrandsExecutionAdapter:
    """Apply AIGP governance around nodes scheduled by Strands."""

    def __init__(
        self,
        plan: OrchestrationPlan,
        runner: PhaseRunner,
        runtime: StrandsRuntimeAdapter,
        *,
        profile: ExecutionProfile,
        context: StepExecutionContext | None = None,
        on_event: OrchestrationEventHook = noop_event,
        usage_provider: ExecutionUsageProvider | None = None,
    ) -> None:
        self._plan = plan
        self._runner = runner
        self._runtime = runtime
        self._governance = GovernedExecution(
            plan,
            profile=profile,
            authorize_step=None,
            context=context,
            on_event=on_event,
            usage_provider=usage_provider,
        )
        self._completed: list[str] = []

    async def run(self) -> OrchestrationOutcome:
        reported = await self._runtime.execute(self._plan, self._invoke_step)
        if tuple(self._completed) != tuple(reported):
            raise RuntimeError("Strands runtime completion evidence does not match governed nodes")
        terminal = self._plan.graph.terminal_step
        if terminal is not None and terminal.id not in self._completed:
            raise RuntimeError("Strands runtime returned before the terminal verification step")
        outcome = OrchestrationOutcome(
            completed=tuple(self._completed),
            terminal_reason="strands_complete",
            planner_used=False,
            graph_name=self._plan.name,
            graph_version=self._plan.version,
            terminal_code=TerminalReason.VERIFIED
            if terminal is not None
            else TerminalReason.COMPLETED,
            graph_digest=self._plan.digest,
        )
        self._governance.event(
            "orchestration.termination",
            reason=outcome.terminal_reason,
            completed_count=len(outcome.completed),
            graph_name=self._plan.name,
            graph_version=self._plan.version,
            terminal_code=outcome.terminal_code.value,
            graph_digest=outcome.graph_digest,
            **self._governance.limit_evidence(),
        )
        return outcome

    async def _invoke_step(self, step_id: str) -> None:
        step = self._plan.graph.get(step_id)
        if step is None:
            raise ValueError(f"Strands selected unknown step {step_id!r}")
        if step_id in self._completed:
            raise ValueError(f"Strands repeated step {step_id!r}")
        self._governance.before(step)
        event = "orchestration.verification" if step.terminal else "orchestration.delegation"
        self._governance.event(event, step_id=step_id, status="started", engine="strands")
        try:
            await self._runner.run_step(step_id)
            self._governance.after(step)
        except Exception as error:
            failure_evidence = self._governance.failed(step, error)
            self._governance.event(
                event,
                step_id=step_id,
                status="failure",
                engine="strands",
                error_type=type(error).__name__,
                **failure_evidence,
            )
            raise
        self._completed.append(step_id)
        self._governance.event(event, step_id=step_id, status="completed", engine="strands")
