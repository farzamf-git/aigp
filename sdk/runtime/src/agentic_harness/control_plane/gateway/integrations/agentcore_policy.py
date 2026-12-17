"""Native AgentCore Policy binding helpers.

This module never evaluates Cedar and never maintains local rate counters.
AgentCore Gateway remains the policy-enforcement point; the reusable client only
carries stable policy/rate references for deployment, registry, and evidence.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentic_harness.governance.policies import GatewayGovernanceBinding

if TYPE_CHECKING:
    from agentic_harness.control_plane.gateway.targets.common import GatewayTargetDefinition

NativeAgentCorePolicyBinding = GatewayGovernanceBinding


def native_policy_references(
    definition: GatewayTargetDefinition,
) -> tuple[str, ...]:
    """Return all native Cedar and rate-limit references bound to a target."""

    return tuple(
        dict.fromkeys(
            (
                *definition.governance.cedar_policy_refs,
                *definition.governance.rate_limit_refs,
            )
        )
    )


def uses_native_agentcore_policy(definition: GatewayTargetDefinition) -> bool:
    """Return whether the target declares native AgentCore governance."""

    return bool(native_policy_references(definition))


__all__ = [
    "NativeAgentCorePolicyBinding",
    "native_policy_references",
    "uses_native_agentcore_policy",
]
