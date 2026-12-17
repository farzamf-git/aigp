"""Storage-neutral plans for atomic lifecycle and decision commits."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5

from agentic_harness.governance.hitl.contracts import (
    DecisionCommand,
    DecisionResult,
    ReviewDecision,
    ReviewEvent,
    ReviewState,
    ReviewTask,
    digest_text,
)
from agentic_harness.governance.hitl.lifecycle import ReviewConflict, resolve


@dataclass(frozen=True)
class TransitionCommitPlan:
    """Task and ordered event that a repository must commit atomically."""

    previous_version: int
    task: ReviewTask
    event: ReviewEvent


@dataclass(frozen=True)
class DecisionCommitPlan:
    """Portable vote facts committed with optional host-owned business mutations."""

    task: ReviewTask
    decision: ReviewDecision
    event: ReviewEvent
    result: DecisionResult
    command_fingerprint: str
    transaction_token: str
    terminal_release: bool
    subject_update_required: bool
    reviewer_vote_key: str


def command_fingerprint(command: DecisionCommand) -> str:
    """Bind an idempotency key to stable caller intent and identity context.

    Authorization decision IDs are deliberately excluded: the host reauthorizes
    every retry, so those server-generated evidence IDs may legitimately change
    while the caller's command remains identical.
    """

    payload = command.model_dump(
        mode="json",
        exclude={
            "idempotency_key",
            "resource_authorization_decision_id",
            "local_assignment_control_id",
            "local_separation_of_duties_control_id",
        },
        exclude_none=False,
    )
    payload["idempotency_digest"] = command.idempotency_digest
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def transaction_token(
    review_id: str,
    idempotency_digest: str,
    *,
    namespace: str = "review-decision",
) -> str:
    """Return a deterministic DynamoDB-compatible client request token."""

    return sha256(f"{namespace}:{review_id}:{idempotency_digest}".encode()).hexdigest()[:36]


def validate_replay_fingerprint(stored: str, command: DecisionCommand) -> None:
    """Reject reuse of one idempotency key for a different command."""

    if stored != command_fingerprint(command):
        raise ReviewConflict("idempotency key was reused with a different decision")


def _event(
    task: ReviewTask,
    event_type: str,
    *,
    sequence: int,
    actor_key: str | None = None,
    attributes: dict[str, str | int | float | bool | None] | None = None,
    occurred_at: datetime | None = None,
    event_id_factory: Callable[[], str] | None = None,
) -> ReviewEvent:
    event_id = (
        event_id_factory()
        if event_id_factory is not None
        else str(uuid5(NAMESPACE_URL, f"hitl-event:{task.review_id}:{sequence}:{event_type}"))
    )
    return ReviewEvent(
        event_id=event_id,
        review_id=task.review_id,
        sequence=sequence,
        event_type=event_type,
        occurred_at=occurred_at or task.updated_at,
        actor_key=actor_key,
        state=task.state,
        attributes=attributes or {},
    )


def prepare_event(
    task: ReviewTask,
    event_type: str,
    *,
    sequence: int | None = None,
    actor_key: str | None = None,
    attributes: dict[str, str | int | float | bool | None] | None = None,
    occurred_at: datetime | None = None,
    event_id_factory: Callable[[], str] | None = None,
) -> ReviewEvent:
    """Prepare one immutable ordered event for an adapter-owned transaction."""

    resolved_sequence = task.version + 1 if sequence is None else sequence
    if resolved_sequence < 1:
        raise ReviewConflict("review event sequence must be positive")
    return _event(
        task,
        event_type,
        sequence=resolved_sequence,
        actor_key=actor_key,
        attributes=attributes,
        occurred_at=occurred_at,
        event_id_factory=event_id_factory,
    )


def prepare_transition(
    previous: ReviewTask,
    updated: ReviewTask,
    *,
    event_type: str,
    actor_key: str | None = None,
    attributes: dict[str, str | int | float | bool | None] | None = None,
    event_id_factory: Callable[[], str] | None = None,
) -> TransitionCommitPlan:
    """Prepare one versioned task/event pair for an all-or-nothing commit."""

    if updated.review_id != previous.review_id or updated.version != previous.version + 1:
        raise ReviewConflict("transition must advance exactly one review version")
    return TransitionCommitPlan(
        previous_version=previous.version,
        task=updated,
        event=prepare_event(
            updated,
            event_type,
            sequence=updated.version + 1,
            actor_key=actor_key,
            attributes=attributes,
            event_id_factory=event_id_factory,
        ),
    )


def prepare_decision(
    task: ReviewTask,
    command: DecisionCommand,
    *,
    now: datetime,
    decision_id_factory: Callable[[], str] | None = None,
    event_id_factory: Callable[[], str] | None = None,
) -> DecisionCommitPlan:
    """Prepare review-owned records for a host transaction."""

    resolved = resolve(task, command, now=now)
    token = transaction_token(task.review_id, command.idempotency_digest)
    decision_id = (
        decision_id_factory()
        if decision_id_factory is not None
        else str(uuid5(NAMESPACE_URL, f"hitl-decision:{token}"))
    )
    decision = ReviewDecision(
        decision_id=decision_id,
        review_id=task.review_id,
        cycle=task.cycle,
        reviewer_key=command.reviewer_key,
        reviewer_principal_ref=command.reviewer_principal_ref,
        authentication_context_ref=command.authentication_context_ref,
        outcome=command.outcome,
        rationale_digest=command.rationale_digest,
        idempotency_digest=command.idempotency_digest,
        resource_authorization_decision_id=command.resource_authorization_decision_id,
        local_assignment_control_id=command.local_assignment_control_id,
        local_separation_of_duties_control_id=(command.local_separation_of_duties_control_id),
        quorum_reached=resolved.state
        in {
            ReviewState.APPROVED,
            ReviewState.DENIED,
            ReviewState.MORE_INFO_REQUIRED,
        },
        decided_at=now,
    )
    terminal_release = resolved.state.value in {"APPROVED", "DENIED"}
    subject_update_required = terminal_release or resolved.state.value == "MORE_INFO_REQUIRED"
    result = DecisionResult(
        task=resolved,
        decision=decision,
        release_pending=terminal_release,
        subject_update_required=subject_update_required,
    )
    event_type = "review.decided" if decision.quorum_reached else "review.vote_recorded"
    return DecisionCommitPlan(
        task=resolved,
        decision=decision,
        event=prepare_event(
            resolved,
            event_type,
            sequence=resolved.version + 1,
            actor_key=command.reviewer_key,
            attributes={
                "outcome": command.outcome.value,
                "cycle": task.cycle,
                "approval_votes": resolved.approval_votes,
                "denial_votes": resolved.denial_votes,
                "required_approvals": task.required_approvals,
                "quorum_reached": decision.quorum_reached,
            },
            occurred_at=now,
            event_id_factory=event_id_factory,
        ),
        result=result,
        command_fingerprint=command_fingerprint(command),
        transaction_token=token,
        terminal_release=terminal_release,
        subject_update_required=subject_update_required,
        reviewer_vote_key=digest_text(f"{task.review_id}:{task.cycle}:{command.reviewer_key}"),
    )
