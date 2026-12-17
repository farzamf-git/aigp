"""Contract-reference validation for governed targets."""

from collections.abc import Iterable

from agentic_harness.governance.policies.contracts import GatewayGovernanceBinding


def validate_governance_binding(
    binding: GatewayGovernanceBinding,
    *,
    cedar_policy_refs: Iterable[str],
    rate_limit_refs: Iterable[str],
    require_governance: bool = True,
) -> GatewayGovernanceBinding:
    """Fail closed when a target references missing policy definitions."""

    if require_governance and not binding.governed:
        raise ValueError("a production target requires a governance binding")
    missing_cedar = set(binding.cedar_policy_refs) - set(cedar_policy_refs)
    missing_rates = set(binding.rate_limit_refs) - set(rate_limit_refs)
    if missing_cedar or missing_rates:
        missing = sorted((*missing_cedar, *missing_rates))
        raise ValueError(f"unknown governance policy references: {', '.join(missing)}")
    return binding
