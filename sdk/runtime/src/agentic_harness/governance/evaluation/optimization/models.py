"""Pure AgentCore Optimization result and approval mechanics."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from pydantic import Field

from agentic_harness.governance.evaluation.contracts.immutability import (
    DeepImmutableSchema as ImmutableSchema,
)
from agentic_harness.governance.evaluation.contracts.models import utc_now


class ConfigurationBundleRef(ImmutableSchema):
    bundle_arn: str = Field(min_length=1)
    version_id: str = Field(min_length=1)


class OptimizationProposal(ImmutableSchema):
    """A generated recommendation that must not be applied automatically."""

    recommendation_id: str = Field(min_length=1)
    recommendation_arn: str = Field(min_length=1)
    recommendation_type: str = Field(min_length=1)
    explanation: str | None = None
    recommended_system_prompt: str | None = None
    recommended_tools: tuple[dict[str, Any], ...] = ()
    configuration_bundle: ConfigurationBundleRef | None = None

    @property
    def digest(self) -> str:
        material = self.model_dump(mode="json", exclude_none=True)
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()


class OptimizationApproval(ImmutableSchema):
    """Human authorization evidence required before an experiment starts."""

    proposal_digest: str = Field(min_length=64, max_length=64)
    reviewer_id: str = Field(min_length=1)
    authorization_decision_id: str = Field(min_length=1)
    gateway_arn: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    action: str = Field(default="evaluation:optimization/start-ab-test")
    approved_at: datetime = Field(default_factory=utc_now)

    def authorizes(
        self,
        proposal: OptimizationProposal,
        *,
        gateway_arn: str,
        environment: str,
        action: str = "evaluation:optimization/start-ab-test",
    ) -> bool:
        """Return whether approval covers the exact experiment authority."""

        return (
            self.proposal_digest == proposal.digest
            and self.gateway_arn == gateway_arn
            and self.environment == environment
            and self.action == action
        )


class ABTestWinner(ImmutableSchema):
    """The statistically acceptable treatment selected from an A/B response."""

    variant_name: str = Field(min_length=1)
    evaluator_arn: str = Field(min_length=1)
    mean: float = Field(ge=0.0, le=1.0)
    control_mean: float = Field(ge=0.0, le=1.0)
    sample_size: int = Field(ge=0)
    significant: bool


def proposal_from_recommendation(response: dict[str, Any]) -> OptimizationProposal:
    """Normalize a completed AgentCore recommendation response."""

    result = response.get("recommendationResult") or {}
    system = result.get("systemPromptRecommendationResult") or {}
    tools = result.get("toolDescriptionRecommendationResult") or {}
    bundle = system.get("configurationBundle") or tools.get("configurationBundle")
    bundle_ref = None
    if bundle and bundle.get("bundleArn") and bundle.get("versionId"):
        bundle_ref = ConfigurationBundleRef(
            bundle_arn=str(bundle["bundleArn"]),
            version_id=str(bundle["versionId"]),
        )
    return OptimizationProposal(
        recommendation_id=str(response["recommendationId"]),
        recommendation_arn=str(response["recommendationArn"]),
        recommendation_type=str(response["type"]),
        explanation=system.get("explanation"),
        recommended_system_prompt=system.get("recommendedSystemPrompt"),
        recommended_tools=tuple(tools.get("tools") or ()),
        configuration_bundle=bundle_ref,
    )


def select_ab_test_winner(
    response: dict[str, Any],
    *,
    min_sample_size: int = 30,
    require_significance: bool = True,
    safety_floors: dict[str, float] | None = None,
) -> ABTestWinner | None:
    """Select a treatment only when every evaluator satisfies its safety floor."""

    safety_floors = safety_floors or {}
    candidates: list[ABTestWinner] = []
    eligible_by_variant: dict[str, set[str]] = {}
    evaluator_arns: set[str] = set()
    for metric in (response.get("results") or {}).get("evaluatorMetrics") or ():
        evaluator_arn = str(metric.get("evaluatorArn") or "")
        if not evaluator_arn:
            continue
        evaluator_arns.add(evaluator_arn)
        control = metric.get("controlStats") or {}
        for variant in metric.get("variantResults") or ():
            sample_size = int(variant.get("sampleSize") or 0)
            significant = bool(variant.get("isSignificant"))
            mean = float(variant.get("mean") or 0.0)
            control_mean = float(control.get("mean") or 0.0)
            if sample_size < min_sample_size or mean <= control_mean:
                continue
            if require_significance and not significant:
                continue
            variant_name = str(variant.get("variantName") or "")
            if not variant_name:
                continue
            floor = safety_floors.get(evaluator_arn)
            if floor is not None and mean < floor:
                continue
            eligible_by_variant.setdefault(variant_name, set()).add(evaluator_arn)
            candidates.append(
                ABTestWinner(
                    variant_name=variant_name,
                    evaluator_arn=evaluator_arn,
                    mean=mean,
                    control_mean=control_mean,
                    sample_size=sample_size,
                    significant=significant,
                )
            )
    complete = [
        candidate
        for candidate in candidates
        if eligible_by_variant.get(candidate.variant_name) == evaluator_arns
    ]
    return max(complete, key=lambda item: item.mean - item.control_mean, default=None)
