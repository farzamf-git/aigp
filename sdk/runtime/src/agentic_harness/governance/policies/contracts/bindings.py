"""Stable references connecting target contracts to governance policies."""

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class GatewayGovernanceBinding(ImmutableSchema):
    """Authorization and traffic policies attached to a target contract."""

    cedar_policy_refs: tuple[str, ...] = Field(default=(), max_length=64)
    rate_limit_refs: tuple[str, ...] = Field(default=(), max_length=64)

    @property
    def governed(self) -> bool:
        """Whether the target declares at least one governance control."""

        return bool(self.cedar_policy_refs or self.rate_limit_refs)
