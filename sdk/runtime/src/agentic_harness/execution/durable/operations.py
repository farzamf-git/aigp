"""Executor actions on durable runs: list, retry and cancel (plan WP EXE-9, race fixes H1, H2, H4).

The actions are coded against :class:`DurableRunBackend`, so the same code runs on the local
backend, the Step Functions backend (``backends.stepfunctions``) and a later Temporal adapter.

* Every action carries an idempotency key. A replay with the same key and request returns the
  first receipt; the same key with another request is refused (H2, H4).
* Cancel goes through the review-task CAS first: it cancels the run's open human-review tasks,
  then stops the run, so a review decision can never land on a cancelled run (H1). The review
  port is structural; Durable does not import HITL.
* Drain is not here: it is a start-path flag in the Routing override store (``DRAIN``) that the
  host checks before it starts a run, while running executions finish.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from agentic_harness.execution.durable.errors import (
    DurableValidationError,
    IdempotencyConflictError,
    InvalidLifecycleTransitionError,
)
from agentic_harness.execution.durable.replay import deterministic_digest


class RunState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    PENDING_REDRIVE = "pending_redrive"


RETRYABLE_STATES = frozenset({RunState.FAILED, RunState.TIMED_OUT, RunState.CANCELLED})


class ExecutorAction(StrEnum):
    RETRY = "retry"
    CANCEL = "cancel"


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_ref: str
    name: str
    state: RunState


@dataclass(frozen=True, slots=True)
class ActionReceipt:
    idempotency_key: str
    action: ExecutorAction
    run_ref: str
    request_digest: str
    state_after: RunState
    cancelled_review_refs: tuple[str, ...] = ()


class DurableRunBackend(Protocol):
    def list_runs(self, *, limit: int) -> tuple[RunSummary, ...]: ...

    def describe(self, run_ref: str) -> RunSummary: ...

    def retry(self, run_ref: str, *, client_token: str) -> RunState: ...

    def cancel(self, run_ref: str, *, cause: str) -> RunState: ...


class ReviewCancellationPort(Protocol):
    """Cancel every non-terminal review task bound to a run through the task-version CAS."""

    def cancel_open_reviews(self, run_ref: str) -> tuple[str, ...]: ...


class ActionLedger(Protocol):
    def get(self, idempotency_key: str) -> ActionReceipt | None: ...

    def put_once(self, receipt: ActionReceipt) -> bool: ...


class InMemoryActionLedger:
    def __init__(self) -> None:
        self._items: dict[str, ActionReceipt] = {}

    def get(self, idempotency_key: str) -> ActionReceipt | None:
        return self._items.get(idempotency_key)

    def put_once(self, receipt: ActionReceipt) -> bool:
        return self._items.setdefault(receipt.idempotency_key, receipt) is receipt


class ExecutorActions:
    def __init__(self, backend: DurableRunBackend, reviews: ReviewCancellationPort, ledger: ActionLedger) -> None:
        self._backend, self._reviews, self._ledger = backend, reviews, ledger

    def _replay(self, key: str, action: ExecutorAction, run_ref: str, actor_ref: str) -> tuple[str, ActionReceipt | None]:
        if not key or len(key) > 128 or not key.isascii() or not key.isprintable():
            raise DurableValidationError("idempotency key must be 1 to 128 printable ASCII characters")
        digest = deterministic_digest({"action": action.value, "run_ref": run_ref, "actor": actor_ref})
        first = self._ledger.get(key)
        if first is not None and first.request_digest != digest:
            raise IdempotencyConflictError("idempotency key belongs to another request")
        return digest, first

    def _record(self, receipt: ActionReceipt) -> ActionReceipt:
        if self._ledger.put_once(receipt):
            return receipt
        winner = self._ledger.get(receipt.idempotency_key)
        if winner is None or winner.request_digest != receipt.request_digest:
            raise IdempotencyConflictError("idempotency key belongs to another request")
        return winner

    def retry(self, run_ref: str, *, idempotency_key: str, actor_ref: str) -> ActionReceipt:
        """Redrive the same run from its failed step (same run identity, so review bindings hold)."""
        digest, first = self._replay(idempotency_key, ExecutorAction.RETRY, run_ref, actor_ref)
        if first is not None:
            return first
        current = self._backend.describe(run_ref).state
        if current not in RETRYABLE_STATES:
            raise InvalidLifecycleTransitionError(f"a {current.value} run cannot be retried")
        state = self._backend.retry(run_ref, client_token=digest)
        return self._record(ActionReceipt(idempotency_key, ExecutorAction.RETRY, run_ref, digest, state))

    def cancel(self, run_ref: str, *, idempotency_key: str, actor_ref: str, cause: str) -> ActionReceipt:
        """Cancel open review tasks first (H1), then stop the run; a settled run is left as it is."""
        digest, first = self._replay(idempotency_key, ExecutorAction.CANCEL, run_ref, actor_ref)
        if first is not None:
            return first
        self._backend.describe(run_ref)  # an unknown or foreign run fails before any review write
        cancelled = self._reviews.cancel_open_reviews(run_ref)
        current = self._backend.describe(run_ref).state
        state = self._backend.cancel(run_ref, cause=cause) if current is RunState.RUNNING else current
        return self._record(ActionReceipt(idempotency_key, ExecutorAction.CANCEL, run_ref, digest, state, cancelled))


class LocalRunBackend:
    """In-memory backend for the isolated rung; same contract as the Step Functions backend."""

    def __init__(self) -> None:
        self.runs: dict[str, RunSummary] = {}
        self.redrive_tokens: list[str] = []

    def add(self, run_ref: str, state: RunState = RunState.RUNNING) -> RunSummary:
        self.runs[run_ref] = RunSummary(run_ref, run_ref.rsplit(":", 1)[-1], state)
        return self.runs[run_ref]

    def list_runs(self, *, limit: int) -> tuple[RunSummary, ...]:
        return tuple(self.runs.values())[:limit]

    def describe(self, run_ref: str) -> RunSummary:
        if run_ref not in self.runs:
            raise DurableValidationError("run is not registered with this backend")
        return self.runs[run_ref]

    def _set(self, run_ref: str, state: RunState) -> RunState:
        self.runs[run_ref] = RunSummary(run_ref, self.describe(run_ref).name, state)
        return state

    def retry(self, run_ref: str, *, client_token: str) -> RunState:
        self.redrive_tokens.append(client_token)
        return self._set(run_ref, RunState.RUNNING)

    def cancel(self, run_ref: str, *, cause: str) -> RunState:
        del cause
        return self._set(run_ref, RunState.CANCELLED)


__all__ = [
    "RETRYABLE_STATES",
    "ActionLedger",
    "ActionReceipt",
    "DurableRunBackend",
    "ExecutorAction",
    "ExecutorActions",
    "InMemoryActionLedger",
    "LocalRunBackend",
    "ReviewCancellationPort",
    "RunState",
    "RunSummary",
]
