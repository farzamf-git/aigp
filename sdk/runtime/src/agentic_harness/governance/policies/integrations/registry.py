"""Registry projection of target governance metadata."""

from agentic_harness.governance.policies.contracts import GatewayGovernanceBinding


def registry_policy_metadata(binding: GatewayGovernanceBinding) -> dict[str, tuple[str, ...]]:
    """Return stable policy metadata for a registry target descriptor."""

    return {
        "cedar_policy_refs": binding.cedar_policy_refs,
        "rate_limit_refs": binding.rate_limit_refs,
    }
