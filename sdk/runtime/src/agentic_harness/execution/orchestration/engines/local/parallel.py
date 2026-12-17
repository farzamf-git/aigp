"""Bounded dependency-wave local reference executor."""

from __future__ import annotations

import asyncio

from agentic_harness.execution.orchestration.definitions import (
    DependencyGraph,
    DependencyStep,
    OrchestrationOutcome,
    OrchestrationPlan,
    Step,
    StepExecutionContext,
    TerminalReason,
)
from agentic_harness.execution.orchestration.engines.protocols import PhaseRunner
from agentic_harness.execution.orchestration.evidence import (
    OrchestrationEventHook,
    emit,
    noop_event,
)
from agentic_harness.execution.orchestration.governance import (
    ExecutionUsageProvider,
    GovernedExecution,
    StepAuthorizer,
)
from agentic_harness.execution.orchestration.profiles import ExecutionProfile


class ParallelGraphExecutor:
    """Authorize a complete wave, then fan out and fan in."""

    def __init__(
        self,
        graph: DependencyGraph | OrchestrationPlan,
        runner: PhaseRunner,
        *,
        max_concurrency: int = 8,
        authorize_step: StepAuthorizer | None = None,
        context: StepExecutionContext | None = None,
        on_event: OrchestrationEventHook = noop_event,
        profile: ExecutionProfile | None = None,
        usage_provider: ExecutionUsageProvider | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        if isinstance(graph, DependencyGraph) and profile is not None:
            raise ValueError(
                "a profile requires a typed OrchestrationPlan, not a legacy DependencyGraph"
            )
        self._graph = graph
        self._runner = runner
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._authorize_step = authorize_step
        self._context = context
        self._on_event = on_event
        self._governance = (
            GovernedExecution(
                graph,
                profile=profile,
                authorize_step=authorize_step,
                context=context,
                on_event=on_event,
                usage_provider=usage_provider,
            )
            if isinstance(graph, OrchestrationPlan)
            else None
        )

    async def run(self, *, already_done: set[str] | None = None) -> OrchestrationOutcome:
        completed = set(already_done or ())
        order = (
            self._graph.graph.order
            if isinstance(self._graph, OrchestrationPlan)
            else self._graph.order
        )
        steps = (
            self._graph.graph.steps
            if isinstance(self._graph, OrchestrationPlan)
            else self._graph.steps
        )
        unknown = completed - set(order)
        if unknown:
            raise ValueError(f"already_done contains unknown steps: {sorted(unknown)}")
        newly_completed: list[str] = []
        while len(completed) < len(steps):
            wave = self._ready(completed)
            if not wave:  # pragma: no cover
                raise RuntimeError("dependency graph made no progress")
            for step in wave:
                if self._governance is not None:
                    self._governance.before(step)
                elif self._authorize_step is not None:
                    self._authorize_step(step.id, self._context)
            self._emit(
                "orchestration.parallel_wave",
                status="started",
                step_count=len(wave),
                step_ids=tuple(step.id for step in wave),
            )
            async with asyncio.TaskGroup() as group:
                for step in wave:
                    group.create_task(self._run_one(step))
            for step in wave:
                completed.add(step.id)
                newly_completed.append(step.id)
            self._emit(
                "orchestration.parallel_wave",
                status="completed",
                step_count=len(wave),
                step_ids=tuple(step.id for step in wave),
            )
        outcome = OrchestrationOutcome(
            completed=tuple(newly_completed),
            terminal_reason="dependency_graph_complete",
            planner_used=False,
            graph_name=self._graph.name if isinstance(self._graph, OrchestrationPlan) else None,
            graph_version=self._graph.version
            if isinstance(self._graph, OrchestrationPlan)
            else None,
            terminal_code=TerminalReason.VERIFIED
            if any(step.terminal for step in steps)
            else TerminalReason.COMPLETED,
            graph_digest=self._graph.digest
            if isinstance(self._graph, OrchestrationPlan)
            else None,
        )
        self._emit(
            "orchestration.termination",
            reason=outcome.terminal_reason,
            planner_used=False,
            completed_count=len(outcome.completed),
            terminal_code=outcome.terminal_code.value,
            graph_digest=outcome.graph_digest,
            **(
                self._governance.limit_evidence()
                if self._governance is not None
                else {}
            ),
        )
        return outcome

    def _ready(self, completed: set[str]) -> tuple[DependencyStep | Step, ...]:
        if isinstance(self._graph, DependencyGraph):
            return self._graph.ready(completed)
        return tuple(
            step
            for step in self._graph.graph.steps
            if step.id not in completed and step.dependencies_satisfied(completed)
        )

    async def _run_one(self, step: DependencyStep | Step) -> None:
        async with self._semaphore:
            event = "orchestration.verification" if step.terminal else "orchestration.delegation"
            self._emit(event, step_id=step.id, status="started")
            try:
                await self._runner.run_step(step.id)
                if self._governance is not None:
                    self._governance.after(step)
            except Exception as error:
                failure_evidence = (
                    self._governance.failed(step, error) if self._governance is not None else None
                )
                self._emit(
                    event,
                    step_id=step.id,
                    status="failure",
                    error_type=type(error).__name__,
                    **(failure_evidence or {}),
                )
                raise
            self._emit(event, step_id=step.id, status="completed")

    def _emit(self, event: str, **fields) -> None:
        if self._governance is not None:
            self._governance.event(event, **fields)
        else:
            emit(self._on_event, event, self._context, **fields)
