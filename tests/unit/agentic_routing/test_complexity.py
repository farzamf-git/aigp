"""Deterministic-first complexity assessment and governed route selection."""

import pytest

from agentic_harness.control_plane.routing import (
    ComplexityAssessment,
    ComplexityFeatureVector,
    ComplexityPolicy,
    ComplexityRouter,
    ComplexitySource,
    ComplexityTier,
    ContentWeightedComplexityCalculator,
    DeterministicComplexityCalculator,
    HybridComplexityCalculator,
    IntersectingRouter,
    RouteChain,
    RouteRequest,
    RouteTarget,
    SemanticRoutingMode,
    complexity_input_from_request,
)
from agentic_harness.control_plane.routing.errors import RoutePlanValidationError


def _target(name: str, model_id: str) -> RouteTarget:
    return RouteTarget(name=name, model_id=model_id)


CHEAP = _target("cheap", "us.amazon.nova-micro-v1:0")
STRONG = _target("strong", "us.anthropic.claude-sonnet-v2:0")
TARGETS = (CHEAP, STRONG)
TIER_TARGETS = {
    ComplexityTier.SIMPLE: (CHEAP.ref,),
    ComplexityTier.MODERATE: (CHEAP.ref, STRONG.ref),
    ComplexityTier.COMPLEX: (STRONG.ref, CHEAP.ref),
}
ZERO_FEATURES = ComplexityFeatureVector(
    input_size=0,
    context_size=0,
    modalities=0,
    schema_depth=0,
    tool_hops=0,
    agent_hops=0,
    retrieval_breadth=0,
    verification=0,
    ambiguity=0,
    declared_risk=0,
    structured_output=0,
)


def _assessment(
    tier: ComplexityTier,
    *,
    score: float = 0.5,
    confidence: float = 1,
    source: ComplexitySource = ComplexitySource.DETERMINISTIC,
) -> ComplexityAssessment:
    return ComplexityAssessment(
        tier=tier,
        score=score,
        confidence=confidence,
        reason_codes=("test-signal",),
        features=ZERO_FEATURES,
        calculator_version="v1",
        feature_policy_version="v1",
        source=source,
    )


class _Calculator:
    def __init__(self, assessment=None, *, raises=False):
        self.assessment = assessment
        self.raises = raises
        self.calls = 0

    def __call__(self, _request):
        self.calls += 1
        if self.raises:
            raise RuntimeError("unavailable")
        return self.assessment


def _router(calculator, *, mode="serve", threshold=0, hook=None):
    return ComplexityRouter(
        calculator,
        TIER_TARGETS,
        TARGETS,
        mode=mode,
        threshold=threshold,
        decision_hook=hook,
    )


def test_complexity_input_is_an_explicit_pii_free_projection():
    request = RouteRequest(
        text="applicant SSN 123-45-6789",
        attributes={
            "context_chars": 200,
            "tool_hops": 3,
            "ambiguity": 0.7,
            "protected_attribute": "must-not-pass",
        },
    )
    projected = complexity_input_from_request(request)
    dumped = projected.model_dump_json()
    assert projected.input_chars == len(request.text)
    assert projected.tool_hops == 3
    assert "123-45-6789" not in dumped
    assert "protected_attribute" not in dumped


def test_deterministic_baseline_is_versioned_and_explainable():
    calculator = DeterministicComplexityCalculator(
        ComplexityPolicy(calculator_version="calc-v2", feature_policy_version="consumer-v3")
    )
    simple = calculator(RouteRequest(prompt_chars=20))
    complex_result = calculator(
        RouteRequest(
            prompt_chars=30_000,
            attributes={
                "modalities": ["text", "pdf", "image", "table", "audio"],
                "context_chars": 65_536,
                "schema_depth": 12,
                "tool_hops": 8,
                "agent_hops": 6,
                "retrieval_breadth": 20,
                "verification_steps": 6,
                "ambiguity": 1,
                "declared_risk": 1,
                "structured_output": True,
            },
        )
    )
    assert simple.tier is ComplexityTier.SIMPLE
    assert complex_result.tier is ComplexityTier.COMPLEX
    assert complex_result.score > simple.score
    assert complex_result.calculator_version == "calc-v2"
    assert complex_result.feature_policy_version == "consumer-v3"
    assert complex_result.reason_codes


def test_complexity_reason_codes_are_bounded_lowercase_labels():
    with pytest.raises(ValueError, match="bounded lowercase"):
        ComplexityAssessment(
            tier=ComplexityTier.SIMPLE,
            score=0.1,
            confidence=1,
            reason_codes=("Uppercase",),
            features=ZERO_FEATURES,
            calculator_version="v1",
            feature_policy_version="v1",
        )


def test_model_estimator_cannot_lower_deterministic_tier():
    baseline = DeterministicComplexityCalculator(
        ComplexityPolicy(simple_max=0.05, moderate_max=0.1)
    )
    estimator = lambda _value: _assessment(  # noqa: E731
        ComplexityTier.SIMPLE,
        score=0.01,
        confidence=0.99,
        source=ComplexitySource.MODEL_ASSISTED,
    )
    hybrid = HybridComplexityCalculator(baseline, estimator)
    result = hybrid(
        RouteRequest(attributes={"ambiguity": 1, "declared_risk": 1, "verification_steps": 6})
    )
    assert result.tier is ComplexityTier.COMPLEX
    assert result.source is ComplexitySource.DETERMINISTIC


def test_model_estimator_may_raise_tier_without_replacing_baseline_features():
    baseline = DeterministicComplexityCalculator()
    estimator = lambda _value: _assessment(  # noqa: E731
        ComplexityTier.COMPLEX,
        score=0.9,
        confidence=0.9,
        source=ComplexitySource.MODEL_ASSISTED,
    )
    result = HybridComplexityCalculator(baseline, estimator)(RouteRequest(prompt_chars=10))
    assert result.tier is ComplexityTier.COMPLEX
    assert result.source is ComplexitySource.MODEL_ASSISTED
    assert result.features == baseline(RouteRequest(prompt_chars=10)).features


def test_router_selects_tier_chain_and_emits_versioned_evidence():
    seen = []
    router = _router(_Calculator(_assessment(ComplexityTier.COMPLEX, score=0.88)), hook=seen.append)
    chain = router.route(RouteRequest())
    assert [target.name for target in chain.targets] == ["strong", "cheap"]
    assert seen[0].score == 0.88
    assert seen[0].calculator_version == "v1"


def test_shadow_observes_without_selecting():
    calculator = _Calculator(_assessment(ComplexityTier.SIMPLE))
    router = _router(calculator, mode=SemanticRoutingMode.SHADOW)
    assert router.route(RouteRequest()) is None
    assert calculator.calls == 1


def test_calculator_failure_falls_through():
    assert _router(_Calculator(raises=True)).route(RouteRequest()) is None


def test_below_threshold_falls_through():
    calculator = _Calculator(_assessment(ComplexityTier.MODERATE, confidence=0.2))
    assert _router(calculator, threshold=0.8).route(RouteRequest()) is None


def test_target_mapping_fails_closed():
    with pytest.raises(RoutePlanValidationError, match="outside the active route plan"):
        ComplexityRouter(
            _Calculator(_assessment(ComplexityTier.SIMPLE)),
            {"simple": ("route-target:ghost@v1",)},
            TARGETS,
        )


class _StaticRouter:
    def __init__(self, targets):
        self.targets = targets

    def route(self, _request):
        return RouteChain(targets=self.targets, plan_id="plan", plan_version="v1")


def test_semantic_and_complexity_can_require_joint_target_agreement():
    router = IntersectingRouter(
        (
            _StaticRouter((CHEAP, STRONG)),
            _StaticRouter((STRONG,)),
        )
    )
    chain = router.route(RouteRequest())
    assert chain.targets == (STRONG,)


def test_joint_routing_abstains_when_planes_conflict():
    router = IntersectingRouter((_StaticRouter((CHEAP,)), _StaticRouter((STRONG,))))
    assert router.route(RouteRequest()) is None


# ---------------------------------------------------------------------------
# Content-assisted (ContentWeightedComplexityCalculator) — content may raise the
# tier while deterministic features remain the non-lowerable safety floor.
# ---------------------------------------------------------------------------


def _content_signal(tier, *, score, confidence=0.9, reasons=("deep-research",)):
    from agentic_harness.control_plane.routing import ComplexityContentSignal

    return ComplexityContentSignal(
        tier=tier, score=score, confidence=confidence, reason_codes=reasons
    )


def test_content_analysis_raises_tier_of_a_feature_simple_prompt():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    calc = ContentWeightedComplexityCalculator(
        baseline,
        lambda _text: _content_signal(ComplexityTier.COMPLEX, score=0.95),
        content_weight=0.7,
    )
    result = calc(RouteRequest(text="do a deep multi-hop research synthesis", prompt_chars=40))
    # Features alone would be SIMPLE; content pulls the tier up.
    assert result.feature_tier is ComplexityTier.SIMPLE
    assert result.content_tier is ComplexityTier.COMPLEX
    # Content leads for a bare prompt and raises the deterministic baseline.
    assert result.tier is ComplexityTier.COMPLEX
    assert result.source is ComplexitySource.MODEL_ASSISTED
    assert "deep-research" in result.reason_codes


def test_content_analysis_cannot_lower_a_feature_heavy_safety_tier():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    # Features strong enough to reach COMPLEX on their own.
    heavy = RouteRequest(
        text="hi",
        prompt_chars=40_000,
        attributes={
            "tool_hops": 10,
            "agent_hops": 8,
            "verification_steps": 8,
            "retrieval_breadth": 30,
            "schema_depth": 12,
            "modality_count": 5,
            "ambiguity": 1,
            "declared_risk": 1,
            "structured_output": True,
        },
    )
    feature_only = baseline(heavy).tier
    assert feature_only is ComplexityTier.COMPLEX
    calc = ContentWeightedComplexityCalculator(
        baseline,
        lambda _text: _content_signal(ComplexityTier.SIMPLE, score=0.05, reasons=("single-step",)),
        content_weight=0.7,
    )
    result = calc(heavy)
    # Content says SIMPLE, but deterministic risk/orchestration evidence is a
    # non-lowerable safety floor.
    assert result.content_tier is ComplexityTier.SIMPLE
    assert result.tier is feature_only
    assert result.score >= baseline(heavy).score


def test_content_analyzer_absent_or_declining_degrades_to_features():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    # No analyzer.
    none_calc = ContentWeightedComplexityCalculator(baseline, None)
    assert none_calc(RouteRequest(prompt_chars=200)).source is ComplexitySource.DETERMINISTIC
    # Analyzer declines (None) and low-confidence both fall back to features.
    declines = ContentWeightedComplexityCalculator(baseline, lambda _t: None)
    assert declines(RouteRequest(text="x")).source is ComplexitySource.DETERMINISTIC
    low_conf = ContentWeightedComplexityCalculator(
        baseline,
        lambda _t: _content_signal(ComplexityTier.COMPLEX, score=0.9, confidence=0.1),
        content_confidence_threshold=0.5,
    )
    assert low_conf(RouteRequest(text="x")).source is ComplexitySource.DETERMINISTIC


def test_content_analyzer_inconsistent_score_and_tier_is_ignored():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    calc = ContentWeightedComplexityCalculator(
        baseline,
        lambda _text: _content_signal(ComplexityTier.COMPLEX, score=0.1),
    )

    result = calc(RouteRequest(text="short request"))

    assert result.source is ComplexitySource.DETERMINISTIC
    assert result.content_tier is None


def test_content_analyzer_input_is_bounded_and_configuration_is_validated():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    seen = []
    calc = ContentWeightedComplexityCalculator(
        baseline,
        lambda text: seen.append(text) or _content_signal(ComplexityTier.SIMPLE, score=0.1),
        max_content_chars=8,
    )

    calc(RouteRequest(text="0123456789"))

    assert seen == ["01234567"]
    with pytest.raises(ValueError, match="content_confidence_threshold"):
        ContentWeightedComplexityCalculator(
            baseline,
            content_confidence_threshold=1.1,
        )
    with pytest.raises(ValueError, match="max_content_chars"):
        ContentWeightedComplexityCalculator(baseline, max_content_chars=0)


def test_zero_content_weight_skips_analyzer():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    seen = []
    calculator = ContentWeightedComplexityCalculator(
        baseline,
        lambda text: seen.append(text) or _content_signal(ComplexityTier.COMPLEX, score=0.9),
        content_weight=0,
    )

    result = calculator(RouteRequest(text="deep research"))

    assert result.source is ComplexitySource.DETERMINISTIC
    assert seen == []


def test_lower_content_verdict_cannot_weaken_deterministic_confidence():
    baseline = DeterministicComplexityCalculator(
        ComplexityPolicy(simple_max=0.05, moderate_max=0.1)
    )
    calculator = ContentWeightedComplexityCalculator(
        baseline,
        lambda _text: _content_signal(
            ComplexityTier.SIMPLE,
            score=0.01,
            confidence=0.6,
            reasons=("single-step",),
        ),
        content_confidence_threshold=0.5,
    )

    result = calculator(
        RouteRequest(
            text="short wording",
            attributes={"ambiguity": 1, "declared_risk": 1, "verification_steps": 6},
        )
    )

    assert result.tier is ComplexityTier.COMPLEX
    assert result.confidence == 1
    assert result.reason_codes[0] != "single-step"


def test_malformed_content_signal_degrades_to_deterministic_evidence():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    calculator = ContentWeightedComplexityCalculator(
        baseline,
        lambda _text: {"tier": "complex", "score": "not-a-score", "confidence": 1},
    )

    result = calculator(RouteRequest(text="deep research"))

    assert result.source is ComplexitySource.DETERMINISTIC


def test_content_evidence_models_reject_partial_or_unbounded_values():
    from agentic_harness.control_plane.routing import (
        ComplexityContentSignal,
        ComplexityRouteDecision,
    )

    with pytest.raises(ValueError, match="content complexity evidence must be complete"):
        ComplexityAssessment(
            tier=ComplexityTier.COMPLEX,
            score=0.9,
            confidence=0.9,
            reason_codes=("deep-research",),
            features=ZERO_FEATURES,
            calculator_version="v1",
            feature_policy_version="v1",
            source=ComplexitySource.MODEL_ASSISTED,
            content_tier=ComplexityTier.COMPLEX,
        )
    with pytest.raises(ValueError, match="bounded lowercase"):
        ComplexityContentSignal(
            tier=ComplexityTier.COMPLEX,
            score=0.9,
            confidence=0.9,
            reason_codes=("free text",),
        )
    with pytest.raises(ValueError, match="decision evidence must be complete"):
        ComplexityRouteDecision(
            mode=SemanticRoutingMode.SHADOW,
            reason="below-threshold",
            content_tier=ComplexityTier.MODERATE,
        )


def test_below_threshold_decision_preserves_complete_content_evidence():
    baseline = DeterministicComplexityCalculator(ComplexityPolicy())
    calculator = ContentWeightedComplexityCalculator(
        baseline,
        lambda _text: _content_signal(
            ComplexityTier.MODERATE,
            score=0.5,
            confidence=0.55,
            reasons=("multi-hop",),
        ),
        content_confidence_threshold=0.5,
    )
    seen = []
    router = _router(calculator, threshold=0.8, hook=seen.append)

    assert router.route(RouteRequest(text="compare two bounded options")) is None
    assert seen[0].reason == "below-threshold"
    assert seen[0].content_tier is ComplexityTier.MODERATE
    assert seen[0].content_confidence == 0.55
    assert seen[0].content_analyzer_version == "content-complexity-v1"
