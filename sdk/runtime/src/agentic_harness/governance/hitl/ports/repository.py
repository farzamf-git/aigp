"""Provider-neutral persistence ports for review state and durable outboxes.

The structural intent protocols deliberately describe every field needed to
deliver and reconcile terminal releases and expiries.  Adapters may use any
database or workflow provider, but cannot hide required delivery bindings
behind application-specific types.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, TypeVar, runtime_checkable

from agentic_harness.governance.hitl.contracts import (
    ClaimCommand,
    DecisionCommand,
    DecisionResult,
    ReviewEvent,
    ReviewPage,
    ReviewState,
    ReviewTask,
)

HostMutationT = TypeVar("HostMutationT")
ReleaseAuthorityT = TypeVar("ReleaseAuthorityT")


@runtime_checkable
class ReviewReleaseIntent(Protocol):
    """Structural terminal-release outbox state.

    ``subject_ref`` is the adopting application's opaque aggregate key; it
    does not imply a Consumer schema or storage implementation.
    """

    review_id: str
    subject_ref: str
    workflow_ref: str
    decision_id: str
    resolution_version: int
    authority_id: str
    authority_version: int
    request_digest: str
    update_ref: str
    event_sequence: int
    status: str
    claim_token: str | None
    lease_expires_at: int | None
    attempts: int
    memory_completed_at: str | None
    output_completed_at: str | None
    temporal_update_id: str | None
    submitted_at: str | None
    completed_at: str | None


@runtime_checkable
class ReviewExpiryIntent(Protocol):
    """Structural expiry outbox state for durable workflow compensation."""

    review_id: str
    subject_ref: str
    workflow_ref: str
    expiry_version: int
    request_digest: str
    update_ref: str
    status: str
    claim_token: str | None
    lease_expires_at: int | None
    attempts: int
    temporal_update_id: str | None
    submitted_at: str | None
    completed_at: str | None


@runtime_checkable
class ReviewRepository(Protocol[HostMutationT, ReleaseAuthorityT]):
    """Host repository for lifecycle state and durable delivery intents.

    ``HostMutationT`` and ``ReleaseAuthorityT`` deliberately remain structural:
    the reusable platform neither imports nor owns a host aggregate or Identity
    authority model. Release and expiry outboxes are nevertheless explicit:
    implementations must expose enough state and operations for deterministic
    claiming, lease recovery, accepted-update reconciliation, and completion.
    """

    def create(self, task: ReviewTask) -> ReviewTask: ...
    def get(self, review_id: str) -> ReviewTask | None: ...
    def list(
        self,
        *,
        tenant_id: str,
        states: tuple[ReviewState, ...] = (),
        assigned_reviewer_key: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> ReviewPage: ...
    def claim(self, review_id: str, command: ClaimCommand) -> ReviewTask: ...
    def release(
        self, review_id: str, *, reviewer_key: str, expected_version: int
    ) -> ReviewTask: ...
    def reopen(
        self, review_id: str, *, payload_version: int, expected_version: int
    ) -> ReviewTask: ...
    def list_due(self, *, now: datetime, limit: int = 100) -> list[ReviewTask]: ...
    def expire(
        self,
        review_id: str,
        *,
        expected_version: int,
        now: datetime,
    ) -> ReviewTask: ...
    def decide_with_subject(
        self,
        review_id: str,
        command: DecisionCommand,
        updated_subject: HostMutationT,
        release_authority: ReleaseAuthorityT | None = None,
    ) -> DecisionResult:
        """Atomically commit review, subject mutation, evidence, and release intent."""

        ...

    def get_release(self, review_id: str) -> ReviewReleaseIntent | None: ...
    def list_release_intents(
        self,
        *,
        now: datetime,
        limit: int = 100,
    ) -> list[ReviewReleaseIntent]: ...
    def claim_release(
        self,
        review_id: str,
        *,
        claim_token: str,
        lease_seconds: int = 300,
        include_submitted: bool = False,
    ) -> ReviewReleaseIntent | None: ...
    def mark_release_step(self, review_id: str, *, claim_token: str, step: str) -> None: ...
    def mark_release_submitted(
        self,
        review_id: str,
        *,
        claim_token: str,
        temporal_update_id: str,
    ) -> None: ...
    def mark_release_workflow_complete(
        self,
        review_id: str,
        *,
        temporal_update_id: str,
    ) -> None: ...
    def mark_release_complete(self, review_id: str, *, claim_token: str) -> None: ...
    def release_is_pending(self, review_id: str) -> bool: ...
    def get_expiry(self, review_id: str) -> ReviewExpiryIntent | None: ...
    def list_expiry_intents(
        self,
        *,
        now: datetime,
        limit: int = 100,
    ) -> list[ReviewExpiryIntent]: ...
    def claim_expiry(
        self,
        review_id: str,
        *,
        claim_token: str,
        lease_seconds: int = 300,
    ) -> ReviewExpiryIntent | None: ...
    def mark_expiry_submitted(
        self,
        review_id: str,
        *,
        claim_token: str,
        temporal_update_id: str,
    ) -> None: ...
    def mark_expiry_complete(
        self,
        review_id: str,
        *,
        temporal_update_id: str,
    ) -> None: ...
    def events(
        self, review_id: str, *, after_sequence: int = 0, limit: int = 100
    ) -> list[ReviewEvent]: ...


__all__ = ["ReviewExpiryIntent", "ReviewReleaseIntent", "ReviewRepository"]
