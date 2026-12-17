"""Thread-safe in-memory state store with real lease/fencing semantics."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from threading import RLock

from agentic_harness.execution.durable.contracts import (
    CancelCommand,
    CompensationCommand,
    DurableExecutionCommand,
    ExecutionRef,
    ExecutionStatus,
    ExternalWait,
    ResumeCommand,
    StepAttempt,
    StepCheckpoint,
    SuspendCommand,
)
from agentic_harness.execution.durable.coordination import (
    LeasePolicy,
    StepClaim,
    require_current_fencing_token,
)
from agentic_harness.execution.durable.errors import (
    ClaimConflictError,
    ExecutionCancelledError,
    InvalidLifecycleTransitionError,
)
from agentic_harness.execution.durable.persistence.journal import ExecutionJournal
from agentic_harness.execution.durable.replay import IdempotencyLedger


@dataclass(slots=True)
class _ExecutionState:
    command: DurableExecutionCommand
    ref: ExecutionRef
    checkpoints: dict[str, StepCheckpoint] = field(default_factory=dict)
    attempts: dict[str, list[StepAttempt]] = field(default_factory=dict)
    claims: dict[str, StepClaim] = field(default_factory=dict)
    fencing: dict[str, int] = field(default_factory=dict)
    wait: ExternalWait | None = None
    compensations: list[str] = field(default_factory=list)


class InMemoryDurableStore:
    """Reference local backend for tests, development, and conformance."""

    def __init__(self, *, lease_policy: LeasePolicy | None = None) -> None:
        self._states: dict[str, _ExecutionState] = {}
        self._lease_policy = lease_policy or LeasePolicy()
        self._ledger = IdempotencyLedger()
        self._journal = ExecutionJournal()
        self._lock = RLock()

    def start(self, command: DurableExecutionCommand) -> ExecutionRef:
        with self._lock:
            found, existing = self._ledger.lookup(
                "start",
                command.effective_idempotency_key,
                command.request_digest,
            )
            if found:
                state = self._states.get(command.execution_id)
                return state.ref if state is not None else existing
            if command.execution_id in self._states:
                current = self._states[command.execution_id]
                if current.command.request_digest != command.request_digest:
                    from agentic_harness.execution.durable.errors import IdempotencyConflictError

                    raise IdempotencyConflictError(
                        "execution_id already exists with a different request digest"
                    )
                return current.ref
            ref = ExecutionRef(
                execution_id=command.execution_id,
                backend="local",
                plan_version=command.plan_version,
                status=ExecutionStatus.RUNNING,
                run_id=command.execution_id,
            )
            self._states[command.execution_id] = _ExecutionState(command, ref)
            self._ledger.record(
                "start",
                command.effective_idempotency_key,
                command.request_digest,
                ref,
            )
            self._journal.append(command.execution_id, "execution.started")
            return ref

    def get(self, execution_id: str) -> ExecutionRef:
        with self._lock:
            return self._state(execution_id).ref

    def completed_steps(self, execution_id: str) -> frozenset[str]:
        with self._lock:
            return frozenset(self._state(execution_id).checkpoints)

    def checkpoints(self, execution_id: str) -> tuple[StepCheckpoint, ...]:
        with self._lock:
            return tuple(self._state(execution_id).checkpoints.values())

    def attempt_count(self, execution_id: str, step_id: str) -> int:
        with self._lock:
            return len(self._state(execution_id).attempts.get(step_id, ()))

    def claim_step(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
        owner_ref: str,
        now: datetime,
    ) -> StepClaim:
        with self._lock:
            state = self._state(execution_id)
            if state.ref.status in {
                ExecutionStatus.CANCELLED,
                ExecutionStatus.CANCELLING,
            }:
                raise ExecutionCancelledError(execution_id)
            existing = state.claims.get(step_id)
            if (
                existing is not None
                and existing.lease_expires_at > now
                and existing.lease_owner_ref != owner_ref
            ):
                raise ClaimConflictError(f"{step_id!r} is claimed by {existing.lease_owner_ref!r}")
            token = state.fencing.get(step_id, 0) + 1
            state.fencing[step_id] = token
            claim = StepClaim(
                execution_id=execution_id,
                step_id=step_id,
                attempt=attempt,
                lease_owner_ref=owner_ref,
                lease_expires_at=self._lease_policy.expires_at(now),
                fencing_token=token,
            )
            state.claims[step_id] = claim
            self._journal.append(
                execution_id,
                "step.claimed",
                step_id=step_id,
                attempt=attempt,
                fencing_token=token,
            )
            return claim

    def renew_claim(self, claim: StepClaim, now: datetime) -> StepClaim:
        with self._lock:
            state = self._state(claim.execution_id)
            current = state.claims.get(claim.step_id)
            if current is None:
                raise ClaimConflictError("claim is no longer active")
            require_current_fencing_token(
                current.fencing_token,
                claim.fencing_token,
            )
            renewed = replace(
                current,
                lease_expires_at=self._lease_policy.expires_at(now),
            )
            state.claims[claim.step_id] = renewed
            return renewed

    def release_claim(self, claim: StepClaim) -> None:
        with self._lock:
            state = self._state(claim.execution_id)
            current = state.claims.get(claim.step_id)
            if current is None:
                return
            require_current_fencing_token(
                current.fencing_token,
                claim.fencing_token,
            )
            state.claims.pop(claim.step_id, None)

    def commit_checkpoint(
        self,
        checkpoint: StepCheckpoint,
        claim: StepClaim,
    ) -> bool:
        with self._lock:
            state = self._state(checkpoint.execution_id)
            if state.ref.status in {
                ExecutionStatus.CANCELLED,
                ExecutionStatus.CANCELLING,
            }:
                raise ExecutionCancelledError(checkpoint.execution_id)
            current = state.claims.get(checkpoint.step_id)
            if current is None:
                raise ClaimConflictError("checkpoint requires an active claim")
            require_current_fencing_token(
                current.fencing_token,
                claim.fencing_token,
            )
            if current.lease_expires_at <= datetime.now(UTC):
                raise ClaimConflictError("claim lease expired before checkpoint")
            existing = state.checkpoints.get(checkpoint.step_id)
            if existing is not None:
                return existing == checkpoint
            state.checkpoints[checkpoint.step_id] = checkpoint
            state.claims.pop(checkpoint.step_id, None)
            self._journal.append(
                checkpoint.execution_id,
                "step.checkpointed",
                step_id=checkpoint.step_id,
                attempt=checkpoint.attempt,
                source=checkpoint.source,
            )
            return True

    def record_attempt(
        self,
        execution_id: str,
        step_id: str,
        failure_class: str,
        error_digest: str,
        retryable: bool,
    ) -> StepAttempt:
        with self._lock:
            state = self._state(execution_id)
            attempt = StepAttempt(
                execution_id=execution_id,
                step_id=step_id,
                attempt=len(state.attempts.get(step_id, ())) + 1,
                failure_class=failure_class,
                error_digest=error_digest,
                recorded_at=datetime.now(UTC),
                retryable=retryable,
            )
            state.attempts.setdefault(step_id, []).append(attempt)
            self._journal.append(
                execution_id,
                "step.failed",
                step_id=step_id,
                attempt=attempt.attempt,
                failure_class=failure_class,
                retryable=retryable,
            )
            return attempt

    def suspend(
        self,
        command: SuspendCommand,
        wait: ExternalWait,
    ) -> ExecutionRef:
        with self._lock:
            found, existing = self._ledger.lookup(
                "suspend",
                command.idempotency_key,
                command.request_digest,
            )
            if found:
                return existing
            state = self._state(command.execution_id)
            self._require_status(
                state,
                {ExecutionStatus.RUNNING},
                "suspend",
            )
            state.wait = wait
            state.ref = replace(state.ref, status=ExecutionStatus.SUSPENDED)
            self._ledger.record(
                "suspend",
                command.idempotency_key,
                command.request_digest,
                state.ref,
            )
            return state.ref

    def resume(self, command: ResumeCommand) -> ExecutionRef:
        with self._lock:
            found, existing = self._ledger.lookup(
                "resume",
                command.idempotency_key,
                command.request_digest,
            )
            if found:
                return existing
            state = self._state(command.execution_id)
            self._require_status(
                state,
                {ExecutionStatus.SUSPENDED},
                "resume",
            )
            if state.wait is None or state.wait.external_ref != command.external_ref:
                raise InvalidLifecycleTransitionError(
                    "resume external_ref does not match the active wait"
                )
            state.wait = None
            state.ref = replace(state.ref, status=ExecutionStatus.RUNNING)
            self._ledger.record(
                "resume",
                command.idempotency_key,
                command.request_digest,
                state.ref,
            )
            return state.ref

    def cancel(self, command: CancelCommand) -> ExecutionRef:
        with self._lock:
            found, existing = self._ledger.lookup(
                "cancel",
                command.idempotency_key,
                command.request_digest,
            )
            if found:
                return existing
            state = self._state(command.execution_id)
            self._require_status(
                state,
                {
                    ExecutionStatus.RUNNING,
                    ExecutionStatus.SUSPENDED,
                    ExecutionStatus.CANCELLING,
                },
                "cancel",
            )
            state.claims.clear()
            state.ref = replace(state.ref, status=ExecutionStatus.CANCELLED)
            self._ledger.record(
                "cancel",
                command.idempotency_key,
                command.request_digest,
                state.ref,
            )
            return state.ref

    def compensate(self, command: CompensationCommand) -> ExecutionRef:
        with self._lock:
            found, existing = self._ledger.lookup(
                "compensate",
                command.idempotency_key,
                command.request_digest,
            )
            if found:
                return existing
            state = self._state(command.execution_id)
            self._require_status(
                state,
                {
                    ExecutionStatus.RUNNING,
                    ExecutionStatus.CANCELLING,
                    ExecutionStatus.COMPENSATING,
                },
                "compensate",
            )
            state.compensations.append(command.compensation_ref)
            state.ref = replace(
                state.ref,
                status=ExecutionStatus.COMPENSATING,
            )
            self._ledger.record(
                "compensate",
                command.idempotency_key,
                command.request_digest,
                state.ref,
            )
            return state.ref

    def complete(self, execution_id: str) -> ExecutionRef:
        with self._lock:
            state = self._state(execution_id)
            self._require_status(
                state,
                {ExecutionStatus.RUNNING, ExecutionStatus.COMPENSATING},
                "complete",
            )
            state.ref = replace(state.ref, status=ExecutionStatus.COMPLETED)
            self._journal.append(execution_id, "execution.completed")
            return state.ref

    def dead_letter(self, execution_id: str, step_id: str) -> ExecutionRef:
        with self._lock:
            state = self._state(execution_id)
            self._require_status(
                state,
                {ExecutionStatus.RUNNING, ExecutionStatus.COMPENSATING},
                "dead-letter",
            )
            state.claims.pop(step_id, None)
            state.ref = replace(
                state.ref,
                status=ExecutionStatus.DEAD_LETTERED,
            )
            self._journal.append(
                execution_id,
                "execution.dead_lettered",
                step_id=step_id,
            )
            return state.ref

    def journal(self, execution_id: str):
        return self._journal.events(execution_id)

    def _state(self, execution_id: str) -> _ExecutionState:
        try:
            return self._states[execution_id]
        except KeyError as exc:
            raise KeyError(f"unknown durable execution {execution_id!r}") from exc

    @staticmethod
    def _require_status(
        state: _ExecutionState,
        allowed: set[ExecutionStatus],
        operation: str,
    ) -> None:
        if state.ref.status not in allowed:
            raise InvalidLifecycleTransitionError(
                f"cannot {operation} execution in {state.ref.status.value!r}"
            )


__all__ = ["InMemoryDurableStore"]
