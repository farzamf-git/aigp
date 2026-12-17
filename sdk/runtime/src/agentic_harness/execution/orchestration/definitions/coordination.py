"""Typed, payload-safe coordination contracts for agent handoffs."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class DeliveryDisposition(StrEnum):
    """Current receiver disposition for a coordinated delivery."""

    PENDING = "pending"
    ACKNOWLEDGED = "acknowledged"
    REJECTED = "rejected"


class CoordinationEnvelope(ImmutableSchema):
    """Machine-readable control envelope around application-owned task data.

    The envelope contains opaque references only. Natural-language task content
    remains in the separately validated input contract and cannot control
    routing, authority, completion, retry, or acceptance.
    """

    schema_version: str = Field(default="1.0", min_length=1, max_length=32)
    message_id: str = Field(min_length=1, max_length=256)
    delivery_id: str = Field(min_length=1, max_length=256)
    correlation_id: str = Field(min_length=1, max_length=256)
    sender_ref: str = Field(min_length=1, max_length=512)
    recipient_ref: str = Field(min_length=1, max_length=512)
    task_ref: str = Field(min_length=1, max_length=512)
    step_ref: str = Field(min_length=1, max_length=256)
    input_contract_ref: str = Field(min_length=1, max_length=512)
    output_contract_ref: str | None = Field(default=None, min_length=1, max_length=512)
    authority_ref: str = Field(min_length=1, max_length=512)
    authority_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=512)
    expires_at: datetime
    disposition: DeliveryDisposition = DeliveryDisposition.PENDING
    assumption_refs: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_unique_references(self) -> CoordinationEnvelope:
        if len(self.assumption_refs) != len(set(self.assumption_refs)):
            raise ValueError("assumption_refs must be unique")
        if len(self.evidence_refs) != len(set(self.evidence_refs)):
            raise ValueError("evidence_refs must be unique")
        return self

    def is_expired(self, *, now: datetime | None = None) -> bool:
        """Return whether delivery is no longer valid."""

        point = now or datetime.now(UTC)
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return point >= expires

    def evidence_projection(self) -> dict[str, str | int | float]:
        """Return bounded identifiers suitable for traces and audit evidence."""

        projected: dict[str, str | int | float] = {
            "coordination.schema_version": self.schema_version,
            "coordination.message_id": self.message_id,
            "coordination.delivery_id": self.delivery_id,
            "coordination.correlation_id": self.correlation_id,
            "coordination.sender_ref": self.sender_ref,
            "coordination.recipient_ref": self.recipient_ref,
            "coordination.task_ref": self.task_ref,
            "coordination.step_ref": self.step_ref,
            "coordination.authority_version": self.authority_version,
            "coordination.disposition": self.disposition.value,
        }
        if self.confidence is not None:
            projected["coordination.confidence"] = self.confidence
        return projected


__all__ = ["CoordinationEnvelope", "DeliveryDisposition"]
