"""Native AgentCore Dogwood-policy and policy-session contracts."""

from __future__ import annotations

from uuid import uuid4

from pydantic import Field, field_validator

from agentic_harness.governance.policies.contracts.cedar import (
    PolicyEnforcementMode,
    PolicyValidationMode,
)
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.contracts.headers import POLICY_SESSION_HEADER  # owner; re-exported


class DogwoodPolicySpec(ImmutableSchema):
    """One deployable AgentCore Dogwood policy.

    Dogwood is Cedar-compatible and can combine request input, session-aware
    temporal history, and supported policy information providers such as
    Bedrock Guardrails. This definition applies to AgentCore Gateway MCP tools.
    """

    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    statement: str = Field(min_length=35, max_length=10_000)
    description: str = Field(
        default="AgentCore Gateway Dogwood authorization policy",
        max_length=4096,
    )
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY
    validation_mode: PolicyValidationMode = PolicyValidationMode.FAIL_ON_ANY_FINDINGS
    version: str = Field(default="v1", min_length=1, max_length=32)
    target_contract_refs: tuple[str, ...] = ()
    action_refs: tuple[str, ...] = ()

    @property
    def ref(self) -> str:
        """Stable, versioned policy reference."""

        return f"dogwood-policy:{self.name}@{self.version}"

    def as_definition(self) -> dict:
        """Render the AgentCore Dogwood policy-definition union member."""

        return {"policy": {"statement": self.statement}}

    def as_create_request(self, policy_engine_id: str) -> dict:
        """Render the native AgentCore CreatePolicy request."""

        return {
            "name": self.name,
            "definition": self.as_definition(),
            "description": self.description,
            "validationMode": self.validation_mode.value,
            "enforcementMode": self.enforcement_mode.value,
            "policyEngineId": policy_engine_id,
        }


# Compatibility name for consumers that adopted the temporal-specific preview.
NativeTemporalPolicySpec = DogwoodPolicySpec


class PolicySessionContext(ImmutableSchema):
    """Opaque AgentCore policy-session identifier propagated between hops."""

    session_id: str = Field(min_length=1, max_length=128)

    @field_validator("session_id")
    @classmethod
    def _safe_header_value(cls, value: str) -> str:
        if not all(
            character.isascii() and (character.isalnum() or character == "-") for character in value
        ):
            raise ValueError(
                "policy session id must contain only ASCII alphanumeric or hyphen characters"
            )
        return value

    def as_headers(self) -> dict[str, str]:
        """Return the public session header expected by AgentCore Gateway."""

        return {POLICY_SESSION_HEADER: self.session_id}

    @classmethod
    def new(cls) -> PolicySessionContext:
        """Create a fresh session after deployment or service invalidation."""

        return cls(session_id=str(uuid4()))

    def rotate(self) -> PolicySessionContext:
        """Return a replacement session; the invalidated ID is never reused."""

        return self.new()
