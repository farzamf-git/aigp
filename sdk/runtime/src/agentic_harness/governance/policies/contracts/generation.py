"""Contracts for AgentCore generated-policy workflows."""

from __future__ import annotations

from pydantic import Field

from agentic_harness.governance.policies.contracts.cedar import (
    PolicyEnforcementMode,
    PolicyValidationMode,
)
from agentic_harness.shared.contracts import ImmutableSchema


class PolicyGenerationSpec(ImmutableSchema):
    """Natural-language policy-generation request scoped to one Gateway."""

    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    resource_arn: str = Field(min_length=20, max_length=1011, pattern=r"^arn:")
    instructions: str = Field(min_length=1, max_length=2_000)

    def as_start_request(self, policy_engine_id: str) -> dict:
        """Render StartPolicyGeneration without auto-promoting its output."""

        return {
            "policyEngineId": policy_engine_id,
            "resource": {"arn": self.resource_arn},
            "content": {"rawText": self.instructions},
            "name": self.name,
        }


class GeneratedPolicyAssetSpec(ImmutableSchema):
    """Explicitly selected generated asset that may be deployed after review."""

    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    policy_generation_id: str = Field(
        min_length=12,
        max_length=59,
        pattern=r"^[A-Za-z][A-Za-z0-9_]*-[a-z0-9_]{10}$",
    )
    policy_generation_asset_id: str = Field(
        min_length=12,
        max_length=59,
        pattern=r"^[A-Za-z][A-Za-z0-9_]*-[a-z0-9_]{10}$",
    )
    description: str = Field(
        default="Reviewed AgentCore generated policy asset",
        max_length=4096,
    )
    enforcement_mode: PolicyEnforcementMode = PolicyEnforcementMode.LOG_ONLY
    validation_mode: PolicyValidationMode = PolicyValidationMode.FAIL_ON_ANY_FINDINGS
    version: str = Field(default="v1", min_length=1, max_length=32)
    target_contract_refs: tuple[str, ...] = ()

    @property
    def ref(self) -> str:
        """Stable, versioned policy reference."""

        return f"generated-policy:{self.name}@{self.version}"

    def as_definition(self) -> dict:
        """Render the selected generated-asset definition."""

        return {
            "policyGeneration": {
                "policyGenerationId": self.policy_generation_id,
                "policyGenerationAssetId": self.policy_generation_asset_id,
            }
        }

    def as_create_request(self, policy_engine_id: str) -> dict:
        """Render CreatePolicy for an explicitly reviewed generated asset."""

        return {
            "name": self.name,
            "definition": self.as_definition(),
            "description": self.description,
            "validationMode": self.validation_mode.value,
            "enforcementMode": self.enforcement_mode.value,
            "policyEngineId": policy_engine_id,
        }
