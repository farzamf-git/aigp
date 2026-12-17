"""Focused tests for provider-neutral architecture-efficiency evaluation."""

import pytest
from pydantic import ValidationError

from agentic_harness.governance.evaluation import (
    ArchitectureEfficiencyEvaluator,
    ArchitectureEfficiencyEvidence,
    EvaluationCase,
    TrajectoryEvidence,
)


def _case() -> EvaluationCase:
    return EvaluationCase(case_id="efficient-journey", input={})


def test_architecture_efficiency_evidence_is_optional_and_bounded():
    trajectory = TrajectoryEvidence(case_id="legacy")
    assert trajectory.architecture_efficiency is None

    with pytest.raises(ValidationError):
        ArchitectureEfficiencyEvidence(context_duplication_ratio=1.01)
    with pytest.raises(ValidationError):
        ArchitectureEfficiencyEvidence(
            tools_exposed=2,
            tools_loaded=3,
        )
    with pytest.raises(ValidationError):
        ArchitectureEfficiencyEvidence(
            tools_exposed=3,
            tools_loaded=2,
            tools_invoked=3,
        )


def test_architecture_efficiency_evaluator_accepts_efficient_trajectory():
    evidence = TrajectoryEvidence(
        case_id="efficient-journey",
        architecture_efficiency=ArchitectureEfficiencyEvidence(
            agent_hops=2,
            model_invocations=3,
            context_duplication_ratio=0.1,
            inherited_context_growth_ratio=0.25,
            tools_exposed=8,
            tools_loaded=4,
            tools_invoked=3,
            sequential_critical_path_ratio=0.6,
            known_intent=True,
            deterministic_bypass_used=True,
        ),
    )
    evaluator = ArchitectureEfficiencyEvaluator(
        max_agent_hops=3,
        max_model_invocations=4,
        max_context_duplication_ratio=0.2,
        max_inherited_context_growth_ratio=0.5,
        max_tools_exposed=10,
        max_tools_loaded=5,
        max_uninvoked_tools=1,
        max_sequential_critical_path_ratio=0.7,
        require_deterministic_bypass_for_known_intents=True,
    )

    result = evaluator.evaluate(_case(), evidence)

    assert result.passed
    assert result.scores[0].attributes["uninvoked_tools"] == 1
    assert result.scores[0].attributes["violations"] == ()


def test_architecture_efficiency_evaluator_reports_all_anti_patterns():
    evidence = TrajectoryEvidence(
        case_id="efficient-journey",
        architecture_efficiency=ArchitectureEfficiencyEvidence(
            agent_hops=6,
            model_invocations=8,
            context_duplication_ratio=0.8,
            inherited_context_growth_ratio=3.0,
            tools_exposed=30,
            tools_loaded=20,
            tools_invoked=2,
            sequential_critical_path_ratio=0.95,
            known_intent=True,
            deterministic_bypass_used=False,
        ),
    )
    evaluator = ArchitectureEfficiencyEvaluator(
        max_agent_hops=3,
        max_model_invocations=4,
        max_context_duplication_ratio=0.2,
        max_inherited_context_growth_ratio=0.5,
        max_tools_exposed=10,
        max_tools_loaded=5,
        max_uninvoked_tools=2,
        max_sequential_critical_path_ratio=0.7,
        require_deterministic_bypass_for_known_intents=True,
    )

    result = evaluator.evaluate(_case(), evidence)

    assert not result.passed
    assert result.scores[0].attributes["violations"] == (
        "agent_hops_exceeded",
        "model_invocations_exceeded",
        "context_duplication_ratio_exceeded",
        "inherited_context_growth_ratio_exceeded",
        "tools_exposed_exceeded",
        "tools_loaded_exceeded",
        "uninvoked_tools_exceeded",
        "sequential_critical_path_ratio_exceeded",
        "deterministic_bypass_missing",
    )


def test_configured_controls_fail_when_measurements_are_missing():
    result = ArchitectureEfficiencyEvaluator(
        max_agent_hops=3,
        max_uninvoked_tools=2,
        require_deterministic_bypass_for_known_intents=True,
    ).evaluate(_case(), TrajectoryEvidence(case_id="efficient-journey"))

    assert not result.passed
    assert result.scores[0].attributes["violations"] == (
        "agent_hops_missing",
        "uninvoked_tools_missing",
        "known_intent_missing",
    )


def test_unknown_intent_does_not_require_deterministic_bypass():
    evidence = TrajectoryEvidence(
        case_id="efficient-journey",
        architecture_efficiency=ArchitectureEfficiencyEvidence(
            known_intent=False,
            deterministic_bypass_used=False,
        ),
    )

    result = ArchitectureEfficiencyEvaluator(
        require_deterministic_bypass_for_known_intents=True,
    ).evaluate(_case(), evidence)

    assert result.passed


@pytest.mark.parametrize(
    ("keyword", "value"),
    [
        ("max_agent_hops", -1),
        ("max_model_invocations", -1),
        ("max_context_duplication_ratio", 1.01),
        ("max_inherited_context_growth_ratio", -0.01),
        ("max_tools_exposed", -1),
        ("max_tools_loaded", -1),
        ("max_uninvoked_tools", -1),
        ("max_sequential_critical_path_ratio", 1.01),
    ],
)
def test_architecture_efficiency_evaluator_rejects_invalid_limits(keyword, value):
    with pytest.raises(ValueError):
        ArchitectureEfficiencyEvaluator(**{keyword: value})
