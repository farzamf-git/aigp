"""Explicit opt-in policy for AgentCore preview evaluation capabilities."""

from __future__ import annotations

from agentic_harness.governance.evaluation.contracts.immutability import DeepImmutableSchema


class PreviewEvaluationProfile(DeepImmutableSchema):
    """Keep preview datasets and insights outside production requirements."""

    name: str = "preview"
    enable_dataset_management: bool = True
    enable_insights: bool = True
    eligible_for_release_gate: bool = False
    requires_isolated_environment: bool = True


__all__ = ["PreviewEvaluationProfile"]
