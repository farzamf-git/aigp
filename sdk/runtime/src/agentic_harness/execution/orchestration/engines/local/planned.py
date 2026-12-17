"""Bounded planner-driven local reference executor."""

from __future__ import annotations

from agentic_harness.execution.orchestration.definitions import (
    DONE,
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
    Planner,
    SkipPredicate,
)
from agentic_harness.execution.orchestration.evidence import OrchestrationEventHook, noop_event
from agentic_harness.execution.orchestration.governance import (
    ExecutionLimitExceeded,
    ExecutionUsageProvider,
    GovernedExecution,
    StepAuthorizer,
)
from agentic_harness.execution.orchestration.profiles import ExecutionProfile


class PlannedExecutor:
    """Plan-act-observe loop with deterministic fallback and governed steps."""

    def __init__(
        self,
        graph: PhaseGraph | OrchestrationPlan,
        runner: PhaseRunner,
        planner: Planner,
        *,
        max_iterations: int,
        skip: SkipPredicate | None = None,
        authorize_step: StepAuthorizer | None = None,
        context: StepExecutionContext | None = None,
        on_event: OrchestrationEventHook = noop_event,
        profile: ExecutionProfile | None = None,
        usage_provider: ExecutionUsageProvider | None = None,
    ) -> None:
        if max_iterations < 1:
            raise ValueError("max_iterations must be >= 1")
        self._plan = coerce_plan(graph)
        self._graph = self._plan.graph
        self._runner = runner
        self._planner = planner
        self._max_iterations = max_iterations
        self._skip = skip or NullSkipPredicate()
        self._governance = GovernedExecution(
            self._plan,
            profile=profile,
            authorize_step=authorize_step,
            context=context,
            on_event=on_event,
            usage_provider=usage_provider,
        )

    async def run(self, record_getter, *, already_done=None) -> OrchestrationOutcome:
        done: list[str] = []
        seen = set(already_done or ())
        unknown = seen - set(self._graph.order)
        if unknown:
            raise ValueError(f"already_done contains unknown steps: {sorted(unknown)}")
        terminal = self._graph.terminal_step
        terminal_id = terminal.id if terminal else None
        reason = "planner_done"

        for _ in range(self._max_iterations):
            try:
                self._governance.begin_iteration(
                    progress_marker=tuple(sorted(seen)),
                )
            except ExecutionLimitExceeded:
                reason = "execution_limit_exhausted"
                break
            record = record_getter()
            if record is None:
                reason = "record_missing"
                break
            remaining = [
                step for step in self._graph.governed_eligible(record, seen) if not step.terminal
            ]
            if not remaining:
                reason = "no_eligible_steps"
                break
            planner_done = set(seen)
            if terminal_id is not None:
                planner_done.add(terminal_id)
            choice = self._planner.plan_next_step(record, planner_done)
            if choice is None:
                await self._run_sequential_remainder(done, seen)
                return self._outcome(done, "planner_fallback")
            if choice == DONE:
                break
            if choice not in {step.id for step in remaining}:
                await self._run_sequential_remainder(done, seen)
                return self._outcome(done, "planner_invalid_choice_fallback")
            await self._run_one(choice, done, seen)
        else:
            reason = "max_iterations"

        if terminal_id is not None and terminal_id not in seen:
            await self._run_one(terminal_id, done, seen)
        return self._outcome(done, reason)

    async def _run_sequential_remainder(self, done: list[str], seen: set[str]) -> None:
        for step in self._graph.steps:
            if step.id in seen or step.terminal:
                continue
            await self._run_one(step.id, done, seen)
        terminal = self._graph.terminal_step
        if terminal is not None and terminal.id not in seen:
            await self._run_one(terminal.id, done, seen)

    async def _run_one(self, step_id: str, done: list[str], seen: set[str]) -> None:
        step = self._graph.get(step_id)
        if step is None:  # pragma: no cover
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
            seen.add(step_id)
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
        seen.add(step_id)

    def _outcome(self, done: list[str], reason: str) -> OrchestrationOutcome:
        terminal_code = (
            TerminalReason.LIMIT_EXHAUSTED
            if reason in {"max_iterations", "execution_limit_exhausted"}
            else TerminalReason.NO_PROGRESS
            if reason in {"record_missing", "no_eligible_steps"}
            else TerminalReason.VERIFIED
            if self._graph.terminal_step is not None
            else TerminalReason.COMPLETED
        )
        outcome = OrchestrationOutcome(
            completed=tuple(done),
            terminal_reason=reason,
            planner_used=True,
            graph_name=self._plan.name,
            graph_version=self._plan.version,
            terminal_code=terminal_code,
            graph_digest=self._plan.digest,
        )
        self._governance.event(
            "orchestration.termination",
            reason=reason,
            planner_used=True,
            completed_count=len(done),
            graph_name=self._plan.name,
            graph_version=self._plan.version,
            terminal_code=terminal_code.value,
            graph_digest=self._plan.digest,
            **self._governance.limit_evidence(),
        )
        return outcome
