"""Immutable Cedar authorization contracts."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class PolicyEnforcementMode(StrEnum):
    """AgentCore Policy definition enforcement mode."""

    LOG_ONLY = "LOG_ONLY"
    ACTIVE = "ACTIVE"


class PolicyValidationMode(StrEnum):
    """How AgentCore handles Cedar validation findings."""

    FAIL_ON_ANY_FINDINGS = "FAIL_ON_ANY_FINDINGS"
    IGNORE_ALL_FINDINGS = "IGNORE_ALL_FINDINGS"


class CedarPrincipalType(StrEnum):
    """Principal types exposed by the AgentCore Gateway Cedar schema."""

    IAM = "AgentCore::IamEntity"
    OAUTH = "AgentCore::OAuthUser"

    @classmethod
    def from_gateway_authorizer(cls, authorizer_type: str) -> CedarPrincipalType:
        """Return the Cedar principal type for an authorizing Gateway mode.

        ``AUTHENTICATE_ONLY`` verifies the SigV4 caller but deliberately does
        not expose a typed principal to AgentCore Policy. A configuration value
        cannot manufacture the missing IAM or OAuth principal context.
        """

        mapping = {
            "AWS_IAM": cls.IAM,
            "CUSTOM_JWT": cls.OAUTH,
        }
        if authorizer_type == "AUTHENTICATE_ONLY":
            raise ValueError(
                "AUTHENTICATE_ONLY does not select an AgentCore Cedar principal "
                "because it exposes no typed caller identity; use AWS_IAM or "
                "CUSTOM_JWT for typed native policy, or enforce authorization "
                "through an interceptor/downstream boundary"
            )
        try:
            return mapping[authorizer_type]
        except KeyError as exc:
            raise ValueError(
                f"unsupported AgentCore Gateway authorizer type: {authorizer_type!r}"
            ) from exc


class CedarPolicySpec(ImmutableSchema):
    """One deployable Cedar statement with safe rollout defaults."""

    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    statement: str = Field(min_length=35, max_length=10_000)
    description: str = Field(
        default="AgentCore Gateway Cedar authorization policy",
        max_length=4096,
    )
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY
    validation_mode: PolicyValidationMode = PolicyValidationMode.FAIL_ON_ANY_FINDINGS
    version: str = Field(default="v1", min_length=1, max_length=32)
    target_contract_refs: tuple[str, ...] = ()

    @property
    def ref(self) -> str:
        """Stable, versioned policy reference."""

        return f"cedar-policy:{self.name}@{self.version}"

    def as_definition(self) -> dict:
        """Render the AgentCore Cedar policy-definition union member."""

        return {"cedar": {"statement": self.statement}}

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
