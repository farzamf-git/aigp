"""Modern Durable coordinator consuming Orchestration-owned transitions."""

from __future__ import annotations

from datetime import UTC, datetime

from agentic_harness.execution.durable.contracts import (
    DurableExecutionCommand,
    ExecutionRef,
    ExecutionStatus,
    ReuseKind,
    StepCheckpoint,
    StepOutcome,
)
from agentic_harness.execution.durable.evidence import classify_failure, emit_durable_event
from agentic_harness.execution.durable.integrations import (
    AuthorityGate,
    DurableEvidenceSink,
    DurableStepRunner,
    ReuseDecision,
    ReuseProvider,
    TransitionProvider,
)
from agentic_harness.execution.durable.lifecycle.dead_letter import retry_decision
from agentic_harness.execution.durable.persistence import DurableStateStore
from agentic_harness.execution.durable.replay import (
    CompatibilityPolicy,
    PermitAllAuthorityGate,
    deterministic_digest,
)


class _NoReuse:
    def evaluate(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> ReuseDecision:
        del execution_id, step_id, attempt
        return ReuseDecision()


class DurableCoordinator:
    """Coordinate durable mechanics without choosing business execution order."""

    def __init__(
        self,
        *,
        runner: DurableStepRunner,
        store: DurableStateStore,
        transitions: TransitionProvider,
        authority: AuthorityGate | None = None,
        reuse: ReuseProvider | None = None,
        compatibility: CompatibilityPolicy | None = None,
        maximum_attempts: int = 3,
        worker_ref: str = "worker:local",
        evidence_sink: DurableEvidenceSink | None = None,
    ) -> None:
        if maximum_attempts < 1:
            raise ValueError("maximum_attempts must be >= 1")
        self._runner = runner
        self._store = store
        self._transitions = transitions
        self._authority = authority or PermitAllAuthorityGate()
        self._reuse = reuse or _NoReuse()
        self._compatibility = compatibility
        self._maximum_attempts = maximum_attempts
        self._worker_ref = worker_ref
        self._evidence_sink = evidence_sink

    async def run(self, command: DurableExecutionCommand) -> ExecutionRef:
        """Start or resume, executing only Orchestration-selected steps."""

        if self._compatibility is not None:
            self._compatibility.validate_plan(command.plan_version)
            self._compatibility.validate_worker()
        self._authority.before_start(command.execution_id)
        ref = self._store.start(command)
        completed = set(self._store.completed_steps(command.execution_id))
        for step_id in sorted(completed):
            self._authority.before_reuse(
                command.execution_id,
                step_id,
                ReuseKind.COMPLETED,
            )
        if ref.status == ExecutionStatus.COMPLETED:
            self._authority.before_completion(command.execution_id)
            return ref
        if ref.status != ExecutionStatus.RUNNING:
            return ref

        emit_durable_event(
            self._evidence_sink,
            "durable.execution.started",
            command,
            completed_count=len(completed),
        )
        while True:
            step_id = self._transitions.next_step(
                command.execution_id,
                frozenset(completed),
            )
            if step_id is None:
                self._authority.before_completion(command.execution_id)
                result = self._store.complete(command.execution_id)
                emit_durable_event(
                    self._evidence_sink,
                    "durable.execution.completed",
                    command,
                    completed_count=len(completed),
                )
                return result
            if step_id in completed:
                raise RuntimeError("transition provider returned an already completed step")
            committed = await self._run_step(command, step_id)
            if not committed:
                return self._store.get(command.execution_id)
            completed.add(step_id)

    async def _run_step(
        self,
        command: DurableExecutionCommand,
        step_id: str,
    ) -> bool:
        attempt = self._store.attempt_count(command.execution_id, step_id) + 1
        self._authority.before_step(command.execution_id, step_id, attempt)
        claim = self._store.claim_step(
            command.execution_id,
            step_id,
            attempt,
            self._worker_ref,
            datetime.now(UTC),
        )
        try:
            reuse = self._reuse.evaluate(
                command.execution_id,
                step_id,
                attempt,
            )
            if reuse.kind != ReuseKind.NONE:
                self._authority.before_reuse(
                    command.execution_id,
                    step_id,
                    reuse.kind,
                )
                outcome = StepOutcome(
                    output_ref=reuse.output_ref,
                    output_digest=reuse.output_digest,
                )
            else:
                outcome = await self._runner.run_step(
                    command.execution_id,
                    step_id,
                    attempt,
                )
            checkpoint = StepCheckpoint(
                execution_id=command.execution_id,
                step_id=step_id,
                attempt=attempt,
                plan_version=command.plan_version,
                input_digest=deterministic_digest(
                    {
                        "request_digest": command.request_digest,
                        "step_id": step_id,
                    }
                ),
                output_ref=outcome.output_ref,
                output_digest=outcome.output_digest,
                target_ref=outcome.target_ref,
                routing_decision_ref=outcome.routing_decision_ref,
                prompt_bundle_ref=outcome.prompt_bundle_ref,
                prompt_version=outcome.prompt_version,
                prompt_digest=outcome.prompt_digest,
                source=("executed" if reuse.kind == ReuseKind.NONE else reuse.kind.value),
                completed_at=datetime.now(UTC),
                fencing_token=claim.fencing_token,
            )
            committed = self._store.commit_checkpoint(checkpoint, claim)
            emit_durable_event(
                self._evidence_sink,
                "durable.step.completed",
                command,
                step_id=step_id,
                attempt=attempt,
                source=checkpoint.source,
            )
            return committed
        except Exception as exc:
            self._store.release_claim(claim)
            failure_class, retryable = classify_failure(exc)
            recorded = self._store.record_attempt(
                command.execution_id,
                step_id,
                failure_class,
                deterministic_digest(
                    {
                        "type": type(exc).__name__,
                        "message": str(exc),
                    }
                ),
                retryable,
            )
            decision = retry_decision(
                attempt=recorded.attempt,
                maximum_attempts=self._maximum_attempts,
                retryable=recorded.retryable,
            )
            emit_durable_event(
                self._evidence_sink,
                "durable.step.failed",
                command,
                step_id=step_id,
                attempt=recorded.attempt,
                failure_class=failure_class,
                retryable=decision.retry,
            )
            if decision.dead_letter:
                self._store.dead_letter(command.execution_id, step_id)
                return False
            raise


__all__ = ["DurableCoordinator"]
