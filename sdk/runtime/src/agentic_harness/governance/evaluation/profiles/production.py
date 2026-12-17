"""Production profile policy without application or SDK coupling."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class ProductionEvaluationProfile(ImmutableSchema):
    """Managed-provider ordering and release-gate degradation policy."""

    name: str = "production"
    provider_order: tuple[str, ...] = ("agentcore", "bedrock", "local")
    require_managed_provider_for_release: bool = True
    allow_local_degraded_result: bool = True
    record_finops: bool = True
    publish_health: bool = True
    publish_ci_artifacts: bool = True
    attributes: dict[str, str] = Field(default_factory=lambda: {"evaluation_profile": "production"})

    @model_validator(mode="after")
    def _provider_order_is_valid(self) -> ProductionEvaluationProfile:
        if not self.provider_order or len(set(self.provider_order)) != len(self.provider_order):
            raise ValueError("provider_order must contain unique provider names")
        if self.require_managed_provider_for_release and not {
            "agentcore",
            "bedrock",
        }.intersection(self.provider_order):
            raise ValueError("a managed provider is required for production release")
        return self
