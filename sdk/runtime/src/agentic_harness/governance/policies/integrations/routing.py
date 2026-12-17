"""Policy metadata propagated with governed route candidates."""

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class RouteGovernanceContext(ImmutableSchema):
    """Authorization and rate references attached to a selected route."""

    target_ref: str = Field(min_length=1)
    cedar_policy_refs: tuple[str, ...] = ()
    rate_limit_refs: tuple[str, ...] = ()

    @property
    def governed(self) -> bool:
        return bool(self.cedar_policy_refs or self.rate_limit_refs)
