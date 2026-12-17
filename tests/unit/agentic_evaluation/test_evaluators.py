"""Focused tests for deterministic evaluators."""

from agentic_harness.governance.evaluation import (
    EvaluationCase,
    ExactMatchEvaluator,
    LatencyBudgetEvaluator,
    MatchMode,
    OutcomeEvaluator,
    RoutingBehaviorEvaluator,
    SpanEvidence,
    SpanStatus,
    StructuredMatchEvaluator,
    TokenBudgetEvaluator,
    ToolCallBudgetEvaluator,
    ToolCallEvidence,
    TrajectoryEvidence,
)


def test_exact_match_supports_injected_normalizer():
    evaluator = ExactMatchEvaluator(normalizer=lambda value: value.strip().lower())
    result = evaluator.evaluate(
        EvaluationCase(case_id="c1", input="x", expected=" Approved "),
        TrajectoryEvidence(case_id="c1", output="approved"),
    )
    assert result.passed
    assert result.scores[0].value == 1.0


def test_structured_subset_and_exact_modes():
    case = EvaluationCase(case_id="c1", input={}, expected={"decision": {"status": "approved"}})
    evidence = TrajectoryEvidence(
        case_id="c1",
        output={"decision": {"status": "approved", "reason": "low-risk"}, "request_id": "r1"},
    )
    assert StructuredMatchEvaluator().evaluate(case, evidence).passed
    assert not StructuredMatchEvaluator(mode=MatchMode.EXACT).evaluate(case, evidence).passed


def test_outcome_reports_missing_path():
    result = OutcomeEvaluator(path="decision.outcome").evaluate(
        EvaluationCase(case_id="c1", input={}, expected={"decision": {"outcome": "ok"}}),
        TrajectoryEvidence(case_id="c1", output={"decision": {}}),
    )
    assert not result.passed
    assert "missing" in result.scores[0].reason


def test_latency_budget_can_be_overridden_per_case():
    evaluator = LatencyBudgetEvaluator(100)
    evidence = TrajectoryEvidence(case_id="c1", latency_ms=150)
    assert not evaluator.evaluate(EvaluationCase(case_id="c1", input={}), evidence).passed
    case = EvaluationCase(case_id="c1", input={}, attributes={"max_latency_ms": 200})
    assert evaluator.evaluate(case, evidence).passed


def test_token_budget_checks_each_limit():
    evidence = TrajectoryEvidence(case_id="c1", input_tokens=80, output_tokens=30)
    case = EvaluationCase(case_id="c1", input={})
    assert TokenBudgetEvaluator(120).evaluate(case, evidence).passed
    assert not TokenBudgetEvaluator(120, max_output_tokens=20).evaluate(case, evidence).passed


def test_tool_call_budget_checks_count_failures_and_allowlist():
    evidence = TrajectoryEvidence(
        case_id="c1",
        tool_calls=(
            ToolCallEvidence(name="lookup"),
            ToolCallEvidence(name="write", succeeded=False, error_type="Denied"),
        ),
    )
    case = EvaluationCase(case_id="c1", input={})
    assert ToolCallBudgetEvaluator(2, max_failures=1).evaluate(case, evidence).passed
    result = ToolCallBudgetEvaluator(
        2,
        max_failures=1,
        allowed_tools=frozenset({"lookup"}),
    ).evaluate(case, evidence)
    assert not result.passed
    assert result.scores[0].attributes["disallowed_tools"] == ("write",)


def test_routing_behavior_evaluator_checks_targets_and_failover_budget():
    evidence = TrajectoryEvidence(
        case_id="c1",
        spans=(
            SpanEvidence(
                name="routing.target",
                status=SpanStatus.ERROR,
                attributes={"target": "primary"},
            ),
            SpanEvidence(
                name="routing.target",
                status=SpanStatus.OK,
                attributes={"target": "fallback"},
            ),
        ),
    )
    case = EvaluationCase(case_id="c1", input={})
    evaluator = RoutingBehaviorEvaluator(
        allowed_targets=frozenset({"primary", "fallback"}),
        max_failed_targets=1,
    )
    assert evaluator.evaluate(case, evidence).passed
    assert not RoutingBehaviorEvaluator(max_failed_targets=0).evaluate(case, evidence).passed


def test_routing_behavior_evaluator_checks_semantic_selection_evidence():
    evidence = TrajectoryEvidence(
        case_id="semantic-route",
        spans=(
            SpanEvidence(
                name="routing.semantic",
                status=SpanStatus.OK,
                attributes={
                    "exemplar_id": "affordability",
                    "selected": "true",
                    "similarity": 0.92,
                    "reason": "selected",
                },
            ),
            SpanEvidence(
                name="routing.target",
                status=SpanStatus.OK,
                attributes={"target": "primary"},
            ),
        ),
    )
    case = EvaluationCase(
        case_id="semantic-route",
        input={},
        attributes={
            "expected_semantic_exemplar": "affordability",
            "expected_semantic_selected": True,
            "min_semantic_similarity": 0.8,
        },
    )
    evaluator = RoutingBehaviorEvaluator(
        allowed_targets=frozenset({"primary"}),
        require_semantic_span=True,
        allowed_semantic_reasons=frozenset({"selected"}),
    )

    assert evaluator.evaluate(case, evidence).passed
    wrong_case = case.model_copy(
        update={
            "attributes": {
                **case.attributes,
                "expected_semantic_exemplar": "credit-risk",
            }
        }
    )
    assert not evaluator.evaluate(wrong_case, evidence).passed
