"""Persistence protocol required by the modern Durable coordinator."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from agentic_harness.execution.durable.contracts import (
    CancelCommand,
    CompensationCommand,
    DurableExecutionCommand,
    ExecutionRef,
    ExternalWait,
    ResumeCommand,
    StepAttempt,
    StepCheckpoint,
    SuspendCommand,
)
from agentic_harness.execution.durable.coordination import StepClaim


@runtime_checkable
class DurableStateStore(Protocol):
    def start(self, command: DurableExecutionCommand) -> ExecutionRef: ...

    def get(self, execution_id: str) -> ExecutionRef: ...

    def completed_steps(self, execution_id: str) -> frozenset[str]: ...

    def attempt_count(self, execution_id: str, step_id: str) -> int: ...

    def claim_step(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
        owner_ref: str,
        now: datetime,
    ) -> StepClaim: ...

    def release_claim(self, claim: StepClaim) -> None: ...

    def commit_checkpoint(
        self,
        checkpoint: StepCheckpoint,
        claim: StepClaim,
    ) -> bool: ...

    def record_attempt(
        self,
        execution_id: str,
        step_id: str,
        failure_class: str,
        error_digest: str,
        retryable: bool,
    ) -> StepAttempt: ...

    def suspend(self, command: SuspendCommand, wait: ExternalWait) -> ExecutionRef: ...

    def resume(self, command: ResumeCommand) -> ExecutionRef: ...

    def cancel(self, command: CancelCommand) -> ExecutionRef: ...

    def compensate(self, command: CompensationCommand) -> ExecutionRef: ...

    def complete(self, execution_id: str) -> ExecutionRef: ...

    def dead_letter(self, execution_id: str, step_id: str) -> ExecutionRef: ...


__all__ = ["DurableStateStore"]
