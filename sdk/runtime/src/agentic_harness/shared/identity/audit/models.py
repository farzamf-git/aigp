"""Unsampled Identity audit and approval evidence models."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class HumanApproval(ImmutableSchema):
    """PII-free evidence that an authenticated human approved a review action."""

    review_id: str
    reviewer_key: str
    outcome: str
    expected_application_version: int = Field(ge=0)
    expected_review_version: int = Field(ge=0)
    idempotency_key_hash: str
    rationale_digest: str
    auth_strength: str | None = None
    authorization_decision_id: str
    assignment_decision_id: str | None = None
    separation_of_duties_decision_id: str | None = None
    approved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AuditEvent(ImmutableSchema):
    """Unsampled five-Ws audit event with references, never PII payloads."""

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    event_type: str
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    principal_key: str | None = None
    principal_type: str | None = None
    agent_id: str | None = None
    agent_version: str | None = None
    workload_id: str | None = None
    authority_id: str | None = None
    authority_version: int | None = None
    job_id: str | None = None
    action: str
    resource_type: str
    resource_key: str
    outcome: str
    reason_class: str
    decision_id: str | None = None
    policy_version: str | None = None
    request_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


__all__ = ["AuditEvent", "HumanApproval"]
