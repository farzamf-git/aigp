"""Production composition profile for native AgentCore policy controls."""

from __future__ import annotations

from pydantic import model_validator

from agentic_harness.governance.policies.contracts import (
    CedarPolicySpec,
    DogwoodPolicySpec,
    GatewayRateLimitPolicy,
    GeneratedPolicyAssetSpec,
    PolicyEnforcementMode,
)
from agentic_harness.governance.policies.integrations.gateway import (
    GatewayPolicyAssociation,
    GatewayPolicyAssociationMode,
)
from agentic_harness.governance.policies.temporal import TemporalEnforcementMode
from agentic_harness.shared.contracts import ImmutableSchema


class ProductionPolicyProfile(ImmutableSchema):
    """Validated policy composition with safe shadow-mode defaults.

    The profile renders policy data only. AgentCore Gateway remains the native
    authorization/rate enforcement boundary; this capability does not install a
    duplicate request interceptor.
    """

    cedar_policies: tuple[CedarPolicySpec, ...] = ()
    dogwood_policies: tuple[DogwoodPolicySpec, ...] = ()
    generated_policies: tuple[GeneratedPolicyAssetSpec, ...] = ()
    rate_limits: tuple[GatewayRateLimitPolicy, ...] = ()
    association: GatewayPolicyAssociation
    host_temporal_mode: TemporalEnforcementMode = TemporalEnforcementMode.LOG_ONLY

    @model_validator(mode="after")
    def _prevent_partial_enforcement(self) -> ProductionPolicyProfile:
        all_policies = (
            *self.cedar_policies,
            *self.dogwood_policies,
            *self.generated_policies,
        )
        if not all_policies:
            raise ValueError("production policy profile requires at least one policy")
        if len(all_policies) > 1_000:
            raise ValueError("AgentCore supports at most 1,000 policies per policy engine")
        temporal_count = sum(
            "when temporal" in policy.statement for policy in self.dogwood_policies
        )
        if temporal_count > 25:
            raise ValueError("AgentCore supports at most 25 temporal policies per policy engine")
        if self.association.mode is GatewayPolicyAssociationMode.ENFORCE:
            inactive = [
                policy.name
                for policy in all_policies
                if policy.enforcement_mode is not PolicyEnforcementMode.ACTIVE
            ]
            if inactive:
                raise ValueError(
                    "Gateway ENFORCE requires ACTIVE policies: " + ", ".join(sorted(inactive))
                )
        return self

    @classmethod
    def log_only(
        cls,
        *,
        policy_engine_arn: str,
        cedar_policies: tuple[CedarPolicySpec, ...] = (),
        dogwood_policies: tuple[DogwoodPolicySpec, ...] = (),
        generated_policies: tuple[GeneratedPolicyAssetSpec, ...] = (),
        rate_limits: tuple[GatewayRateLimitPolicy, ...] = (),
        host_temporal_mode: TemporalEnforcementMode = TemporalEnforcementMode.LOG_ONLY,
    ) -> ProductionPolicyProfile:
        """Build the mandatory initial production rollout profile."""

        shadow_cedar = tuple(
            policy.model_copy(update={"enforcement_mode": PolicyEnforcementMode.LOG_ONLY})
            for policy in cedar_policies
        )
        shadow_temporal = tuple(
            policy.model_copy(update={"enforcement_mode": PolicyEnforcementMode.LOG_ONLY})
            for policy in dogwood_policies
        )
        shadow_generated = tuple(
            policy.model_copy(update={"enforcement_mode": PolicyEnforcementMode.LOG_ONLY})
            for policy in generated_policies
        )
        return cls(
            cedar_policies=shadow_cedar,
            dogwood_policies=shadow_temporal,
            generated_policies=shadow_generated,
            rate_limits=rate_limits,
            association=GatewayPolicyAssociation(policy_engine_arn=policy_engine_arn),
            host_temporal_mode=host_temporal_mode,
        )
