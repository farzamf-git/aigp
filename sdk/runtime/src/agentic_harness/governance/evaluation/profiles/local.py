"""Offline profile for local development and hermetic CI."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import Field

from agentic_harness.governance.evaluation.datasets.bundles import (
    EvaluatorFactory,
    deterministic_evaluator_registry,
)
from agentic_harness.shared.contracts import ImmutableSchema


class LocalEvaluationProfile(ImmutableSchema):
    """Local profile metadata with no network or credential requirements."""

    name: str = "local"
    enforce_budget: bool = True
    provider_order: tuple[str, ...] = ("local",)
    attributes: dict[str, str] = Field(default_factory=lambda: {"evaluation_profile": "local"})

    def evaluator_registry(self) -> Mapping[str, EvaluatorFactory]:
        return deterministic_evaluator_registry()
