"""Resource and invocation authorization models."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.context import IdentityContext


class DecisionEffect(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ResourceContext(ImmutableSchema):
    """Host-resolved resource ownership and classification for authorization."""

    resource_type: str
    resource_id: str
    security_domain_id: str | None = None
    tenant_id: str | None = None
    owner_principal_key: str | None = None
    classification: str | None = None
    residency_region: str | None = None
    contract_version: str | None = None
    target_definition_version: str | None = None
    attributes: dict[str, str | int | bool | tuple[str, ...]] = Field(default_factory=dict)

    @property
    def resource(self) -> str:
        return f"{self.resource_type}:{self.resource_id}"


class InvocationContext(ImmutableSchema):
    """Bounded request evidence used for policy, replay protection, and tracing."""

    request_id: str | None = None
    trace_id: str | None = None
    span_id: str | None = None
    idempotency_key_hash: str | None = None
    risk_band: str | None = None
    source_class: str | None = None
    expected_resource_version: int | None = Field(default=None, ge=0)
    authentication_freshness_seconds: int | None = Field(default=None, ge=0)
    policy_session_id: str | None = None


class AuthorizationRequest(ImmutableSchema):
    """One authorization question at a trust boundary."""

    context: IdentityContext
    action: str
    resource_type: str
    resource_id: str
    resource_context: ResourceContext | None = None
    invocation_context: InvocationContext | None = None
    attributes: dict[str, str | int | bool | tuple[str, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_resource_context(self) -> AuthorizationRequest:
        if self.resource_context is not None and (
            self.resource_context.resource_type != self.resource_type
            or self.resource_context.resource_id != self.resource_id
        ):
            raise ValueError("AuthorizationRequest resource fields must match resource_context")
        return self

    @property
    def resource(self) -> str:
        return f"{self.resource_type}:{self.resource_id}"


class AuthorizationDecision(ImmutableSchema):
    """A deterministic decision and its evidence references."""

    effect: DecisionEffect
    reason: str
    decision_id: str = Field(default_factory=lambda: str(uuid4()))
    policy_version: str | None = None
    determining_policies: tuple[str, ...] = ()
    enforced: bool = True
    decided_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def permitted(self) -> bool:
        return self.effect == DecisionEffect.ALLOW or not self.enforced


__all__ = [
    "AuthorizationDecision",
    "AuthorizationRequest",
    "DecisionEffect",
    "InvocationContext",
    "ResourceContext",
]
