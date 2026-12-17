"""Explainable complexity selection evidence with a deterministic safety floor.

Produces versioned :class:`ComplexityAssessment` evidence (score, tier, feature
vector, reason codes) that :class:`~agentic_harness.control_plane.routing.ComplexityRouter` maps to a
target chain. Three calculators, in increasing capability:

- :class:`DeterministicComplexityCalculator` — the mandatory offline baseline: a
  weighted score over a PII-free :class:`ComplexityInput` (sizes, hops, risk).
- :class:`HybridComplexityCalculator` — the conservative feature-only path: an
  optional :class:`ComplexityEstimator` may *raise* the tier when confident but
  can never lower the deterministic tier.
- :class:`ContentWeightedComplexityCalculator` — the primary calculator: an
  injected :class:`ContentComplexityAnalyzer` judges the prompt *content* itself
  (deep-research / multi-hop / single-step) and is weighted highest, blended with
  the feature score. The deterministic feature tier remains a **non-lowerable
  safety floor** (content may raise it, never lower it), and it degrades to the
  feature-only assessment when the analyzer is absent, declines, or errors.

The estimator sees only the feature contract; the content analyzer sees only
host-authorized text and returns bounded, content-free evidence. Authorization,
PII redaction, egress policy, and model invocation stay host-owned.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from agentic_harness.control_plane.routing.plans.models import (
    ComplexityAssessment,
    ComplexityContentSignal,
    ComplexityFeatureVector,
    ComplexityInput,
    ComplexitySource,
    ComplexityTier,
    RouteRequest,
)


class ComplexityEstimator(Protocol):
    """Optional model/semantic estimator over an allowlisted feature contract."""

    def __call__(self, value: ComplexityInput) -> ComplexityAssessment | None: ...


class ContentComplexityAnalyzer(Protocol):
    """Analyze the prompt's actual content and return bounded difficulty evidence.

    Receives host-approved text (the host owns authorization, PII redaction,
    egress policy, and model invocation) and returns a
    :class:`ComplexityContentSignal` — a tier/score/confidence plus short reason
    codes (``deep-research``, ``multi-hop``, ...). Returns ``None`` when it has no
    confident opinion. The analyzer must not leak its input into the result.
    """

    def __call__(self, text: str) -> ComplexityContentSignal | None: ...


def _bounded_int(value: object, *, default: int = 0, maximum: int) -> int:
    try:
        return max(0, min(maximum, int(value)))
    except (TypeError, ValueError):
        return default


def _bounded_float(value: object, *, default: float = 0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def complexity_input_from_request(request: RouteRequest) -> ComplexityInput:
    """Project a route request into the explicit, PII-free complexity contract."""

    attrs = request.attributes
    modalities = attrs.get("modalities", ())
    modality_count = (
        len(modalities)
        if isinstance(modalities, (tuple, list, set, frozenset))
        else attrs.get("modality_count", 1)
    )
    return ComplexityInput(
        input_chars=max(request.prompt_chars, len(request.text or "")),
        context_chars=_bounded_int(attrs.get("context_chars"), maximum=10_000_000),
        modality_count=max(1, _bounded_int(modality_count, default=1, maximum=32)),
        schema_depth=_bounded_int(attrs.get("schema_depth"), maximum=64),
        tool_hops=_bounded_int(attrs.get("tool_hops"), maximum=100),
        agent_hops=_bounded_int(attrs.get("agent_hops"), maximum=100),
        retrieval_breadth=_bounded_int(attrs.get("retrieval_breadth"), maximum=10_000),
        verification_steps=_bounded_int(attrs.get("verification_steps"), maximum=100),
        ambiguity=_bounded_float(attrs.get("ambiguity")),
        declared_risk=_bounded_float(attrs.get("declared_risk")),
        structured_output=bool(attrs.get("structured_output", False)),
    )


@dataclass(frozen=True)
class ComplexityPolicy:
    """Versioned weights and tier boundaries for deterministic assessment."""

    calculator_version: str = "v1"
    feature_policy_version: str = "v1"
    simple_max: float = 0.35
    moderate_max: float = 0.7
    weights: Mapping[str, float] | None = None

    def resolved_weights(self) -> Mapping[str, float]:
        return self.weights or {
            "input_size": 0.08,
            "context_size": 0.08,
            "modalities": 0.08,
            "schema_depth": 0.09,
            "tool_hops": 0.10,
            "agent_hops": 0.10,
            "retrieval_breadth": 0.08,
            "verification": 0.10,
            "ambiguity": 0.12,
            "declared_risk": 0.12,
            "structured_output": 0.05,
        }


class DeterministicComplexityCalculator:
    """Mandatory offline baseline producing score, tier, and feature evidence."""

    def __init__(self, policy: ComplexityPolicy | None = None) -> None:
        self._policy = policy or ComplexityPolicy()
        if not 0 <= self._policy.simple_max < self._policy.moderate_max <= 1:
            raise ValueError("complexity tier thresholds must satisfy 0 <= simple < moderate <= 1")

    @property
    def policy(self) -> ComplexityPolicy:
        """The versioned weights + tier thresholds this calculator uses."""

        return self._policy

    def __call__(self, request: RouteRequest) -> ComplexityAssessment:
        value = complexity_input_from_request(request)
        features = ComplexityFeatureVector(
            input_size=min(1, value.input_chars / 32_768),
            context_size=min(1, value.context_chars / 65_536),
            modalities=min(1, max(0, value.modality_count - 1) / 4),
            schema_depth=min(1, value.schema_depth / 12),
            tool_hops=min(1, value.tool_hops / 8),
            agent_hops=min(1, value.agent_hops / 6),
            retrieval_breadth=min(1, value.retrieval_breadth / 20),
            verification=min(1, value.verification_steps / 6),
            ambiguity=value.ambiguity,
            declared_risk=value.declared_risk,
            structured_output=1.0 if value.structured_output else 0.0,
        )
        weights = self._policy.resolved_weights()
        weighted = {
            name: float(getattr(features, name)) * max(0.0, float(weight))
            for name, weight in weights.items()
        }
        denominator = sum(max(0.0, float(weight)) for weight in weights.values()) or 1
        score = max(0.0, min(1.0, sum(weighted.values()) / denominator))
        tier = (
            ComplexityTier.SIMPLE
            if score <= self._policy.simple_max
            else ComplexityTier.MODERATE
            if score <= self._policy.moderate_max
            else ComplexityTier.COMPLEX
        )
        reasons = tuple(
            name.replace("_", "-")
            for name, value in sorted(weighted.items(), key=lambda item: item[1], reverse=True)
            if value > 0
        )[:3] or ("baseline",)
        return ComplexityAssessment(
            tier=tier,
            score=score,
            confidence=1.0,
            reason_codes=reasons,
            features=features,
            calculator_version=self._policy.calculator_version,
            feature_policy_version=self._policy.feature_policy_version,
        )


_TIER_ORDER = {
    ComplexityTier.SIMPLE: 0,
    ComplexityTier.MODERATE: 1,
    ComplexityTier.COMPLEX: 2,
}
_RANK_TO_TIER = {rank: tier for tier, rank in _TIER_ORDER.items()}


def _tier_for_score(score: float, *, simple_max: float, moderate_max: float) -> ComplexityTier:
    if score <= simple_max:
        return ComplexityTier.SIMPLE
    if score <= moderate_max:
        return ComplexityTier.MODERATE
    return ComplexityTier.COMPLEX


class HybridComplexityCalculator:
    """Combine mandatory deterministic evidence with an optional estimator.

    The estimator receives only :class:`ComplexityInput`. It may raise the safe
    tier when sufficiently confident, but can never silently lower it. Retained
    for callers that want the conservative feature-only path; new hosts should
    prefer :class:`ContentWeightedComplexityCalculator`.
    """

    def __init__(
        self,
        baseline: DeterministicComplexityCalculator,
        estimator: ComplexityEstimator | None = None,
        *,
        estimator_confidence_threshold: float = 0.6,
    ) -> None:
        if not 0 <= estimator_confidence_threshold <= 1:
            raise ValueError("estimator_confidence_threshold must be between 0 and 1")
        self._baseline = baseline
        self._estimator = estimator
        self._threshold = estimator_confidence_threshold

    def __call__(self, request: RouteRequest) -> ComplexityAssessment:
        baseline = self._baseline(request)
        if self._estimator is None:
            return baseline
        try:
            estimate = self._estimator(complexity_input_from_request(request))
        except Exception:
            return baseline
        if estimate is None or estimate.confidence < self._threshold:
            return baseline
        if _TIER_ORDER[estimate.tier] < _TIER_ORDER[baseline.tier]:
            return baseline
        return estimate.model_copy(
            update={
                "features": baseline.features,
                "calculator_version": baseline.calculator_version,
                "feature_policy_version": baseline.feature_policy_version,
                "source": ComplexitySource.MODEL_ASSISTED,
                "score": max(baseline.score, estimate.score),
            }
        )


class ContentWeightedComplexityCalculator:
    """Content-assisted complexity with a deterministic non-lowerable safety floor.

    This is the primary calculator. It computes the deterministic feature score
    (sizes/hops/risk) AND asks an injected :class:`ContentComplexityAnalyzer` to
    judge the *prompt content itself* (deep research, multi-hop, multi-step
    synthesis, ...). With the default ``content_weight``, content leads when it
    identifies difficulty that structured features missed. It may raise the
    selected tier, but it can never lower the deterministic feature tier. This
    prevents a probabilistic analyzer, prompt injection, or malformed model
    verdict from routing a high-risk request to a weaker target.

    When no analyzer is configured, or it declines / errors, the calculator
    degrades to the deterministic feature-only assessment (fail-safe).

    The returned :class:`ComplexityAssessment` carries the blended tier/score
    plus the per-source evidence (``feature_tier``/``feature_score`` and
    ``content_tier``/``content_score``/``content_reason_codes``) so the decision
    is fully explainable.
    """

    def __init__(
        self,
        baseline: DeterministicComplexityCalculator,
        analyzer: ContentComplexityAnalyzer | None = None,
        *,
        content_weight: float = 0.7,
        content_confidence_threshold: float = 0.5,
        max_content_chars: int = 16_384,
    ) -> None:
        if not 0 <= content_weight <= 1:
            raise ValueError("content_weight must be between 0 and 1")
        if not 0 <= content_confidence_threshold <= 1:
            raise ValueError("content_confidence_threshold must be between 0 and 1")
        if not 1 <= max_content_chars <= 65_536:
            raise ValueError("max_content_chars must be between 1 and 65536")
        self._baseline = baseline
        self._analyzer = analyzer
        self._content_weight = content_weight
        self._threshold = content_confidence_threshold
        self._max_content_chars = max_content_chars

    def __call__(self, request: RouteRequest) -> ComplexityAssessment:
        baseline = self._baseline(request)
        if (
            self._analyzer is None
            or self._content_weight == 0
            or not (request.text and request.text.strip())
        ):
            return baseline

        try:
            raw_signal = self._analyzer(request.text[: self._max_content_chars])
            signal = (
                ComplexityContentSignal.model_validate(raw_signal)
                if raw_signal is not None
                else None
            )
        except Exception:  # noqa: BLE001 - analysis failure degrades to features
            return baseline
        if signal is None or signal.confidence < self._threshold:
            return baseline

        policy = self._baseline.policy
        score_tier = _tier_for_score(
            signal.score,
            simple_max=policy.simple_max,
            moderate_max=policy.moderate_max,
        )
        if score_tier is not signal.tier:
            # Do not let a self-contradictory model response influence routing.
            return baseline

        cw = self._content_weight
        weighted_score = (cw * signal.score) + ((1 - cw) * baseline.score)
        content_rank = _TIER_ORDER[signal.tier]
        feature_rank = _TIER_ORDER[baseline.tier]
        weighted_tier = _tier_for_score(
            weighted_score,
            simple_max=policy.simple_max,
            moderate_max=policy.moderate_max,
        )
        # Content leads at the default weight, but deterministic evidence is a
        # hard safety floor. At lower content weights, only the weighted result
        # may raise the baseline.
        proposed_rank = content_rank if cw >= 0.5 else _TIER_ORDER[weighted_tier]
        final_rank = max(feature_rank, proposed_rank)
        final_tier = _RANK_TO_TIER[final_rank]
        score_floor = {
            ComplexityTier.SIMPLE: 0.0,
            ComplexityTier.MODERATE: min(1.0, policy.simple_max + 1e-6),
            ComplexityTier.COMPLEX: min(1.0, policy.moderate_max + 1e-6),
        }[final_tier]
        final_score = max(baseline.score, weighted_score, score_floor)
        content_raised_tier = final_rank > feature_rank
        # Lead with the evidence that determined the selected safety tier, then
        # retain the advisory evidence for explainability.
        reasons: list[str] = []
        ordered_reasons = (
            (*signal.reason_codes, *baseline.reason_codes)
            if content_raised_tier
            else (*baseline.reason_codes, *signal.reason_codes)
        )
        for code in ordered_reasons:
            if code not in reasons:
                reasons.append(code)
        reason_codes = tuple(reasons[:8]) or ("content-weighted",)

        return ComplexityAssessment(
            tier=final_tier,
            score=final_score,
            # A lower/equal advisory content verdict cannot weaken the
            # deterministic route indirectly through the confidence gate.
            confidence=signal.confidence if content_raised_tier else baseline.confidence,
            reason_codes=reason_codes,
            features=baseline.features,
            calculator_version=baseline.calculator_version,
            feature_policy_version=baseline.feature_policy_version,
            source=ComplexitySource.MODEL_ASSISTED,
            content_tier=signal.tier,
            content_score=signal.score,
            content_confidence=signal.confidence,
            content_reason_codes=signal.reason_codes,
            content_analyzer_version=signal.analyzer_version,
            feature_tier=baseline.tier,
            feature_score=baseline.score,
        )
