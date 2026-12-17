"""Portable offline evaluation bundles and allowlisted evaluator construction."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agentic_harness.governance.evaluation.contracts.models import (
    DatasetManifest,
    EvaluationCase,
    EvaluationRun,
    RegressionBudget,
    TrajectoryEvidence,
)
from agentic_harness.governance.evaluation.contracts.protocols import Evaluator
from agentic_harness.governance.evaluation.datasets.memory import InMemoryDataset
from agentic_harness.governance.evaluation.evaluators import (
    ArchitectureEfficiencyEvaluator,
    ExactMatchEvaluator,
    LatencyBudgetEvaluator,
    OutcomeEvaluator,
    RoutingBehaviorEvaluator,
    StructuredMatchEvaluator,
    TokenBudgetEvaluator,
    ToolCallBudgetEvaluator,
)
from agentic_harness.governance.evaluation.execution.runner import EvaluationRunner
from agentic_harness.governance.evaluation.trajectories.memory import InMemoryTrajectories

EvaluatorFactory = Callable[[dict[str, Any]], Evaluator]


class EvaluatorSpec(BaseModel):
    """One allowlisted evaluator and its validated constructor arguments."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: str = Field(min_length=1, max_length=128)
    options: dict[str, Any] = Field(default_factory=dict)


class EvaluationBundle(BaseModel):
    """Versioned dataset, normalized evidence, evaluator, and gate definition."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest: DatasetManifest
    cases: tuple[EvaluationCase, ...]
    trajectories: tuple[TrajectoryEvidence, ...]
    evaluators: tuple[EvaluatorSpec, ...]
    budget: RegressionBudget | None = None
    run_attributes: dict[str, Any] = Field(default_factory=dict)


def _constructor(factory: Callable[..., Evaluator]) -> EvaluatorFactory:
    return lambda options: factory(**options)


def deterministic_evaluator_registry() -> dict[str, EvaluatorFactory]:
    """Return a fresh registry of AIGP-owned deterministic evaluators."""

    return {
        "exact_match": _constructor(ExactMatchEvaluator),
        "structured_match": _constructor(StructuredMatchEvaluator),
        "outcome": _constructor(OutcomeEvaluator),
        "latency_budget": _constructor(LatencyBudgetEvaluator),
        "token_budget": _constructor(TokenBudgetEvaluator),
        "tool_call_budget": _constructor(ToolCallBudgetEvaluator),
        "routing_behavior": _constructor(RoutingBehaviorEvaluator),
        "architecture_efficiency": _constructor(ArchitectureEfficiencyEvaluator),
    }


def load_bundle(path: str | Path) -> EvaluationBundle:
    """Load and strictly validate one JSON evaluation bundle."""

    return EvaluationBundle.model_validate_json(Path(path).read_text(encoding="utf-8"))


def build_evaluator(
    spec: EvaluatorSpec,
    *,
    registry: Mapping[str, EvaluatorFactory] | None = None,
) -> Evaluator:
    """Build only an explicitly registered evaluator implementation."""

    factories = registry or deterministic_evaluator_registry()
    try:
        factory = factories[spec.kind]
    except KeyError as error:
        raise ValueError(f"unsupported evaluator kind: {spec.kind!r}") from error
    return factory(dict(spec.options))


def run_bundle(
    bundle: EvaluationBundle,
    *,
    registry: Mapping[str, EvaluatorFactory] | None = None,
    enforce_budget: bool = True,
) -> EvaluationRun:
    """Execute a portable bundle through the reusable evaluation engine."""

    return EvaluationRunner(
        build_evaluator(spec, registry=registry) for spec in bundle.evaluators
    ).run(
        InMemoryDataset(bundle.manifest, bundle.cases),
        InMemoryTrajectories(bundle.trajectories),
        budget=bundle.budget,
        enforce_budget=enforce_budget,
        attributes=bundle.run_attributes,
    )
