"""Pure lifecycle transitions shared by every storage adapter."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from agentic_harness.governance.hitl.contracts import (
    ClaimCommand,
    DecisionCommand,
    ReviewState,
    ReviewTask,
)
from agentic_harness.governance.hitl.lifecycle.errors import (
    ReviewAlreadyResolved,
    ReviewConflict,
    ReviewLeaseDenied,
)

if TYPE_CHECKING:
    from agentic_harness.governance.hitl.telemetry import HitlEvidence
    from agentic_harness.shared.contracts import SafeReference

AuthorizationHook = Callable[[str, ReviewTask, str], None]


def _reject_past_due(task: ReviewTask, *, now: datetime) -> None:
    """Prevent a human mutation after the review SLA has elapsed."""

    if task.due_at is not None and task.due_at <= now:
        raise ReviewConflict("review deadline passed")


def request(
    task: ReviewTask,
    *,
    evidence: HitlEvidence | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
) -> ReviewTask:
    """Record creation of an already-persisted review task."""

    if evidence is not None:
        evidence.requested(source=task.source.value, references=evidence_references)
    return task


def claim(
    task: ReviewTask,
    command: ClaimCommand,
    *,
    now: datetime,
    authorize: AuthorizationHook | None = None,
    evidence: HitlEvidence | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
) -> ReviewTask:
    """Acquire or renew a bounded lease after authorization and version checks."""

    if authorize is not None:
        authorize("review:claim", task, command.reviewer_principal_ref or command.reviewer_key)
    if task.version != command.expected_version:
        raise ReviewConflict("review version changed")
    _reject_past_due(task, now=now)
    if task.state.terminal:
        raise ReviewAlreadyResolved("review is terminal")
    if task.state == ReviewState.MORE_INFO_REQUIRED:
        raise ReviewConflict("review requires new information before reopening")
    if (
        task.state == ReviewState.CLAIMED
        and task.assigned_reviewer_key != command.reviewer_key
        and task.lease_expires_at
        and task.lease_expires_at > now
    ):
        raise ReviewLeaseDenied("review has a live lease")
    claimed = task.model_copy(
        update={
            "state": ReviewState.CLAIMED,
            "assigned_reviewer_key": command.reviewer_key,
            "lease_expires_at": now + timedelta(seconds=command.lease_seconds),
            "updated_at": now,
            "version": task.version + 1,
        }
    )
    if evidence is not None:
        evidence.claimed(source=task.source.value, references=evidence_references)
    return claimed


def release(
    task: ReviewTask,
    *,
    reviewer_key: str,
    expected_version: int,
    now: datetime,
    authorize: AuthorizationHook | None = None,
    evidence: HitlEvidence | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
) -> ReviewTask:
    """Release a lease held by the same authorized reviewer."""

    if authorize is not None:
        authorize("review:release", task, reviewer_key)
    if task.version != expected_version:
        raise ReviewConflict("review version changed")
    if task.state != ReviewState.CLAIMED or task.assigned_reviewer_key != reviewer_key:
        raise ReviewLeaseDenied("review is not leased by this reviewer")
    released = task.model_copy(
        update={
            "state": ReviewState.OPEN,
            "assigned_reviewer_key": None,
            "lease_expires_at": None,
            "updated_at": now,
            "version": task.version + 1,
        }
    )
    if evidence is not None:
        evidence.released(source=task.source.value, references=evidence_references)
    return released


def resolve(
    task: ReviewTask,
    command: DecisionCommand,
    *,
    now: datetime,
    authorize: AuthorizationHook | None = None,
    evidence: HitlEvidence | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
) -> ReviewTask:
    """Record one reviewer vote and resolve only when its threshold is reached."""

    if authorize is not None:
        authorize("review:decide", task, command.reviewer_principal_ref or command.reviewer_key)
    if task.version != command.expected_review_version:
        raise ReviewConflict("review version changed")
    if task.payload_version != command.expected_payload_version:
        raise ReviewConflict("review payload version changed")
    _reject_past_due(task, now=now)
    if task.state.terminal:
        raise ReviewAlreadyResolved("review is terminal")
    if task.state != ReviewState.CLAIMED or task.assigned_reviewer_key != command.reviewer_key:
        raise ReviewLeaseDenied("review is not leased by this reviewer")
    if task.lease_expires_at is None or task.lease_expires_at <= now:
        raise ReviewLeaseDenied("review lease expired")
    approval_votes = task.approval_votes
    denial_votes = task.denial_votes
    if command.outcome.value == ReviewState.APPROVED.value:
        approval_votes += 1
        threshold_reached = approval_votes >= task.required_approvals
        next_state = ReviewState.APPROVED if threshold_reached else ReviewState.OPEN
    elif command.outcome.value == ReviewState.DENIED.value:
        denial_votes += 1
        threshold_reached = denial_votes >= task.required_approvals
        next_state = ReviewState.DENIED if threshold_reached else ReviewState.OPEN
    else:
        threshold_reached = True
        next_state = ReviewState.MORE_INFO_REQUIRED
    resolved = task.model_copy(
        update={
            "state": next_state,
            "approval_votes": approval_votes,
            "denial_votes": denial_votes,
            "assigned_reviewer_key": None,
            "lease_expires_at": None,
            "updated_at": now,
            "decided_at": now if threshold_reached else None,
            "payload_version": (
                command.expected_payload_version + 1
                if next_state == ReviewState.MORE_INFO_REQUIRED
                else task.payload_version
            ),
            "version": task.version + 1,
        }
    )
    if evidence is not None:
        evidence.decided(
            source=task.source.value,
            outcome=command.outcome.value,
            references=evidence_references,
        )
    return resolved


def reopen(
    task: ReviewTask,
    *,
    payload_version: int,
    expected_version: int,
    now: datetime,
) -> ReviewTask:
    """Open a new review cycle only after a newer business payload is durable."""

    if task.version != expected_version:
        raise ReviewConflict("review version changed")
    if task.state != ReviewState.MORE_INFO_REQUIRED:
        raise ReviewConflict("only reviews awaiting information can be reopened")
    if task.payload_version is not None and payload_version <= task.payload_version:
        raise ReviewConflict("review payload version did not advance")
    return task.model_copy(
        update={
            "state": ReviewState.OPEN,
            "payload_version": payload_version,
            "cycle": task.cycle + 1,
            "approval_votes": 0,
            "denial_votes": 0,
            "decided_at": None,
            "updated_at": now,
            "version": task.version + 1,
        }
    )


def expire(task: ReviewTask, *, now: datetime) -> ReviewTask:
    """Expire a due, non-terminal review without inventing a human decision."""

    if task.state.terminal:
        raise ReviewAlreadyResolved("review is terminal")
    if task.due_at is None or task.due_at > now:
        raise ReviewConflict("review is not due for expiry")
    return task.model_copy(
        update={
            "state": ReviewState.EXPIRED,
            "assigned_reviewer_key": None,
            "lease_expires_at": None,
            "updated_at": now,
            "decided_at": now,
            "version": task.version + 1,
        }
    )


def cancel(task: ReviewTask, *, now: datetime) -> ReviewTask:
    """Cancel a non-terminal review through a host-authorized control path."""

    if task.state.terminal:
        raise ReviewAlreadyResolved("review is terminal")
    return task.model_copy(
        update={
            "state": ReviewState.CANCELLED,
            "assigned_reviewer_key": None,
            "lease_expires_at": None,
            "updated_at": now,
            "decided_at": now,
            "version": task.version + 1,
        }
    )
