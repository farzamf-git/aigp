"""Deterministic local reference executor."""

from __future__ import annotations

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationOutcome,
    OrchestrationPlan,
    PhaseGraph,
    StepExecutionContext,
    TerminalReason,
    coerce_plan,
)
from agentic_harness.execution.orchestration.engines.protocols import (
    NullSkipPredicate,
    PhaseRunner,
    SkipPredicate,
)
from agentic_harness.execution.orchestration.evidence import OrchestrationEventHook, noop_event
from agentic_harness.execution.orchestration.governance import (
    ExecutionUsageProvider,
    GovernedExecution,
    StepAuthorizer,
)
from agentic_harness.execution.orchestration.profiles import ExecutionProfile


class SequentialExecutor:
    """Run a fixed graph while applying the selected enforcement profile."""

    def __init__(
        self,
        graph: PhaseGraph | OrchestrationPlan,
        runner: PhaseRunner,
        *,
        skip: SkipPredicate | None = None,
        authorize_step: StepAuthorizer | None = None,
        context: StepExecutionContext | None = None,
        on_event: OrchestrationEventHook = noop_event,
        profile: ExecutionProfile | None = None,
        usage_provider: ExecutionUsageProvider | None = None,
    ) -> None:
        self._plan = coerce_plan(graph)
        self._graph = self._plan.graph
        self._runner = runner
        self._skip = skip or NullSkipPredicate()
        self._governance = GovernedExecution(
            self._plan,
            profile=profile,
            authorize_step=authorize_step,
            context=context,
            on_event=on_event,
            usage_provider=usage_provider,
        )

    async def run(self, *, already_done: set[str] | None = None) -> OrchestrationOutcome:
        done: list[str] = []
        seen = set(already_done or ())
        unknown = seen - set(self._graph.order)
        if unknown:
            raise ValueError(f"already_done contains unknown steps: {sorted(unknown)}")
        terminal = self._graph.terminal_step
        for step in self._graph.steps:
            if step.id in seen or step.terminal:
                continue
            await self._run_one(step.id, done)
        if terminal is not None and terminal.id not in seen and terminal.id not in done:
            await self._run_one(terminal.id, done)
        outcome = OrchestrationOutcome(
            completed=tuple(done),
            terminal_reason="sequential_complete",
            planner_used=False,
            graph_name=self._plan.name,
            graph_version=self._plan.version,
            terminal_code=TerminalReason.VERIFIED
            if terminal is not None
            else TerminalReason.COMPLETED,
            graph_digest=self._plan.digest,
        )
        self._terminate(outcome)
        return outcome

    async def _run_one(self, step_id: str, done: list[str]) -> None:
        step = self._graph.get(step_id)
        if step is None:  # pragma: no cover - graph-owned id.
            raise ValueError(f"unknown orchestration step: {step_id!r}")
        self._governance.before(step)
        if self._skip.should_skip(step_id):
            self._governance.after(step)
            self._governance.event(
                "orchestration.verification" if step.terminal else "orchestration.delegation",
                step_id=step_id,
                status="skipped",
            )
            done.append(step_id)
            return
        event = "orchestration.verification" if step.terminal else "orchestration.delegation"
        self._governance.event(event, step_id=step_id, status="started")
        try:
            await self._runner.run_step(step_id)
            self._governance.after(step)
        except Exception as error:
            failure_evidence = self._governance.failed(step, error)
            self._governance.event(
                event,
                step_id=step_id,
                status="failure",
                error_type=type(error).__name__,
                **failure_evidence,
            )
            raise
        self._governance.event(event, step_id=step_id, status="completed")
        done.append(step_id)

    def _terminate(self, outcome: OrchestrationOutcome) -> None:
        self._governance.event(
            "orchestration.termination",
            reason=outcome.terminal_reason,
            planner_used=outcome.planner_used,
            completed_count=len(outcome.completed),
            graph_name=outcome.graph_name,
            graph_version=outcome.graph_version,
            terminal_code=outcome.terminal_code.value,
            graph_digest=outcome.graph_digest,
            **self._governance.limit_evidence(),
        )
