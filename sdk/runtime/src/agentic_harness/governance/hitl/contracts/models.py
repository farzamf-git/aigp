"""Portable review contracts containing references, never business payloads."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator


def utc_now() -> datetime:
    """Return an aware UTC timestamp."""

    return datetime.now(UTC)


def digest_text(value: str) -> str:
    """Return a stable SHA-256 digest for sensitive free text."""

    return sha256(value.encode("utf-8")).hexdigest()


class ReviewState(StrEnum):
    """Lifecycle states owned by the review state machine."""

    OPEN = "OPEN"
    CLAIMED = "CLAIMED"
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    MORE_INFO_REQUIRED = "MORE_INFO_REQUIRED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"

    @property
    def terminal(self) -> bool:
        """Return whether no further reviewer transition is permitted."""

        return self in {
            ReviewState.APPROVED,
            ReviewState.DENIED,
            ReviewState.EXPIRED,
            ReviewState.CANCELLED,
        }


class ReviewSource(StrEnum):
    """Portable reason classes that can request human review."""

    ASSESSMENT = "assessment"
    QUALITY = "quality"
    GUARDRAIL = "guardrail"
    DEAD_LETTER = "dead_letter"


class ReviewOutcome(StrEnum):
    """Human decision outcomes supported by the portable lifecycle."""

    APPROVED = "APPROVED"
    DENIED = "DENIED"
    MORE_INFO_REQUIRED = "MORE_INFO_REQUIRED"


DecisionOutcome = ReviewOutcome


class ReviewTask(BaseModel):
    """Durable task whose business payload remains behind ``payload_ref``."""

    model_config = ConfigDict(extra="forbid")

    review_id: str
    tenant_id: str
    subject_ref: str = Field(min_length=1)
    workflow_ref: str | None = Field(default=None, min_length=1)
    authority_id: str | None = None
    authority_version: int | None = Field(default=None, ge=1)
    actor_binding_ref: str | None = Field(default=None, min_length=1, max_length=256)
    source: ReviewSource
    category: str
    payload_ref: str
    payload_version: int | None = Field(default=None, ge=0)
    cycle: int = Field(default=1, ge=1)
    state: ReviewState = ReviewState.OPEN
    priority: int = Field(default=50, ge=0, le=100)
    required_approvals: int = Field(default=1, ge=1, le=10)
    approval_votes: int = Field(default=0, ge=0)
    denial_votes: int = Field(default=0, ge=0)
    assigned_reviewer_key: str | None = None
    lease_expires_at: datetime | None = None
    due_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    decided_at: datetime | None = None
    version: int = Field(default=0, ge=0)
    trace_id: str | None = None
    policy_version: str | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_legacy_terminal_lease(cls, value: Any) -> Any:
        """Clear stale leases without fabricating missing decision evidence."""

        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        terminal_values = {
            item for state in ReviewState if state.terminal for item in (state, state.value)
        }
        if value.get("state") not in terminal_values:
            return normalized
        if (
            value.get("assigned_reviewer_key") is not None
            or value.get("lease_expires_at") is not None
        ):
            normalized["assigned_reviewer_key"] = None
            normalized["lease_expires_at"] = None
        return normalized

    @model_validator(mode="after")
    def validate_state(self) -> ReviewTask:
        """Reject state/lease combinations that cannot be persisted safely."""

        if self.state == ReviewState.CLAIMED:
            if not self.assigned_reviewer_key or self.lease_expires_at is None:
                raise ValueError("CLAIMED reviews require an assignee and lease expiry")
        elif self.assigned_reviewer_key is not None or self.lease_expires_at is not None:
            raise ValueError("only CLAIMED reviews may retain an assignee or lease")
        if (self.state.terminal or self.state == ReviewState.MORE_INFO_REQUIRED) and (
            self.decided_at is None
        ):
            raise ValueError("decided or terminal reviews require decided_at")
        if (
            not self.state.terminal
            and self.state != ReviewState.MORE_INFO_REQUIRED
            and self.decided_at is not None
        ):
            raise ValueError("non-terminal reviews cannot have decided_at")
        if self.state == ReviewState.APPROVED and self.approval_votes < self.required_approvals:
            raise ValueError("APPROVED reviews require the approval quorum")
        if self.state == ReviewState.DENIED and self.denial_votes < self.required_approvals:
            raise ValueError("DENIED reviews require the denial quorum")
        return self


class ClaimCommand(BaseModel):
    """Optimistic command for acquiring or renewing one review lease."""

    model_config = ConfigDict(extra="forbid")

    reviewer_key: str
    reviewer_principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authentication_context_ref: str | None = Field(default=None, min_length=1, max_length=256)
    expected_version: int = Field(ge=0)
    lease_seconds: int = Field(default=900, ge=30, le=86400)


class DecisionCommand(BaseModel):
    """Idempotent, authorization-bound command for resolving one review."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    reviewer_key: str
    reviewer_principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authentication_context_ref: str | None = Field(default=None, min_length=1, max_length=256)
    outcome: ReviewOutcome
    rationale_digest: str
    expected_review_version: int = Field(ge=0)
    expected_payload_version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=1, max_length=128)
    resource_authorization_decision_id: str = Field(
        validation_alias=AliasChoices(
            "resource_authorization_decision_id",
            "authorization_decision_id",
        )
    )
    local_assignment_control_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "local_assignment_control_id",
            "assignment_decision_id",
        ),
    )
    local_separation_of_duties_control_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "local_separation_of_duties_control_id",
            "separation_of_duties_decision_id",
        ),
    )

    @property
    def idempotency_digest(self) -> str:
        """Return a non-secret representation of the caller's idempotency key."""

        return digest_text(self.idempotency_key)

    @property
    def authorization_decision_id(self) -> str:
        """Compatibility alias for the resource-aware policy decision."""

        return self.resource_authorization_decision_id

    @property
    def assignment_decision_id(self) -> str | None:
        """Compatibility alias for local assignment-control evidence."""

        return self.local_assignment_control_id

    @property
    def separation_of_duties_decision_id(self) -> str | None:
        """Compatibility alias for local separation-of-duties evidence."""

        return self.local_separation_of_duties_control_id


class ReviewDecision(BaseModel):
    """Immutable evidence of one accepted reviewer vote."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    decision_id: str
    review_id: str
    cycle: int = Field(default=1, ge=1)
    reviewer_key: str
    reviewer_principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authentication_context_ref: str | None = Field(default=None, min_length=1, max_length=256)
    outcome: ReviewOutcome
    rationale_digest: str
    idempotency_digest: str
    resource_authorization_decision_id: str = Field(
        validation_alias=AliasChoices(
            "resource_authorization_decision_id",
            "authorization_decision_id",
        )
    )
    local_assignment_control_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "local_assignment_control_id",
            "assignment_decision_id",
        ),
    )
    local_separation_of_duties_control_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "local_separation_of_duties_control_id",
            "separation_of_duties_decision_id",
        ),
    )
    quorum_reached: bool = False
    decided_at: datetime = Field(default_factory=utc_now)

    @property
    def authorization_decision_id(self) -> str:
        """Compatibility alias for the resource-aware policy decision."""

        return self.resource_authorization_decision_id

    @property
    def assignment_decision_id(self) -> str | None:
        """Compatibility alias for local assignment-control evidence."""

        return self.local_assignment_control_id

    @property
    def separation_of_duties_decision_id(self) -> str | None:
        """Compatibility alias for local separation-of-duties evidence."""

        return self.local_separation_of_duties_control_id


class ReviewEvent(BaseModel):
    """Ordered, bounded stream item; attributes must remain PII-free."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    review_id: str
    sequence: int = Field(ge=1)
    event_type: str
    occurred_at: datetime = Field(default_factory=utc_now)
    actor_key: str | None = None
    state: ReviewState
    attributes: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ReviewPage(BaseModel):
    """One authorized page from a review queue."""

    model_config = ConfigDict(extra="forbid")

    items: list[ReviewTask]
    next_cursor: str | None = None


class ReviewQueueQuery(BaseModel):
    """Portable queue filters supplied after identity/policy authorization."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    states: tuple[ReviewState, ...] = ()
    assigned_reviewer_key: str | None = None
    limit: int = Field(default=50, ge=1, le=100)
    cursor: str | None = None


class DecisionResult(BaseModel):
    """Result returned after the host atomically commits a decision plan."""

    model_config = ConfigDict(extra="forbid")

    task: ReviewTask
    decision: ReviewDecision
    replayed: bool = False
    release_pending: bool = True
    subject_update_required: bool = True
    attributes: dict[str, Any] = Field(default_factory=dict)


class ReviewResumeRequest(BaseModel):
    """Reference-only continuation request consumed by a Durable adapter."""

    model_config = ConfigDict(extra="forbid")

    review_ref: str
    subject_ref: str
    workflow_ref: str
    decision_ref: str
    resolution_version: int = Field(ge=1)
    outcome: ReviewOutcome
    idempotency_digest: str


class ReviewResumeAcceptance(BaseModel):
    """Provider-neutral acknowledgement of an accepted continuation."""

    model_config = ConfigDict(extra="forbid")

    update_id: str | None = Field(default=None, min_length=1, max_length=256)
    stage: Literal["ACCEPTED", "COMPLETED"]

    @model_validator(mode="after")
    def validate_acceptance(self) -> ReviewResumeAcceptance:
        """Require an update handle while allowing synchronous completion."""

        if self.stage == "ACCEPTED" and self.update_id is None:
            raise ValueError("accepted asynchronous continuation requires update_id")
        return self
