"""Graded evaluators: an injected LLM-as-judge and a human-label calibration check.

Both classes satisfy the :class:`~agentic_harness.governance.evaluation.contracts.protocols.Evaluator` protocol,
so the deterministic :class:`~agentic_harness.governance.evaluation.runner.EvaluationRunner` consumes
them unchanged. Neither imports an inference client or an AWS SDK: the judgment is
supplied through an injected ``score_fn`` callable that a host composes over its own
model transport. The reusable package therefore stays offline and deterministic in
structure even when a caller wires a real model behind the seam.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from agentic_harness.governance.evaluation.contracts.models import (
    EvaluationCase,
    EvaluationResult,
    EvaluationScore,
    TrajectoryEvidence,
)
from agentic_harness.shared.contracts import ImmutableSchema


class JudgeVerdict(ImmutableSchema):
    """One graded judgment produced by an injected scorer.

    ``value`` is a normalized 0..1 quality score; ``reason`` is a short, PII-safe
    rationale the host is responsible for keeping free of applicant data. The host's
    ``score_fn`` returns this; the evaluator turns it into an ``EvaluationScore``.
    """

    value: float
    reason: str | None = None
    attributes: dict[str, Any] = {}


# A judge callable scores one case + observed trajectory. It is injected by the
# host (e.g. wrapping an LLM Converse call), so this module never imports inference.
ScoreFn = Callable[[EvaluationCase, TrajectoryEvidence], JudgeVerdict]


class LlmJudgeEvaluator:
    """Grade a trajectory with an injected model judgment against a threshold.

    The judge passes when its normalized ``value`` is at or above ``threshold``.
    ``score_fn`` is injected — the module contains no model transport — so the same
    evaluator serves an offline fake judge in tests and a real LLM judge in the app.
    A ``value`` outside 0..1 is clamped so a misbehaving judge cannot corrupt the run.
    """

    def __init__(
        self,
        score_fn: ScoreFn,
        *,
        threshold: float = 0.7,
        name: str = "llm_judge",
    ) -> None:
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be within 0..1")
        self._score_fn = score_fn
        self._threshold = threshold
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        verdict = self._score_fn(case, evidence)
        value = min(1.0, max(0.0, float(verdict.value)))
        passed = value >= self._threshold
        score = EvaluationScore(
            name=self._name,
            value=value,
            passed=passed,
            threshold=self._threshold,
            reason=verdict.reason
            or (f"judged {value:.2f} {'>=' if passed else '<'} threshold {self._threshold:.2f}"),
            attributes=dict(verdict.attributes),
        )
        return EvaluationResult(
            case_id=case.case_id,
            evaluator=self._name,
            scores=(score,),
            passed=passed,
            duration_ms=(time.perf_counter() - started) * 1000,
        )


class CalibrationEvaluator:
    """Check an injected judge's score against a human label within a tolerance.

    Calibration keeps an LLM judge honest: the case carries a human-assigned
    ``label_score`` (read from ``case.expected`` by ``label_key``, or from
    ``case.attributes`` as a fallback), and the judge is considered calibrated for
    that case when ``|judge_value - label_score| <= tolerance``. This is how a judge
    is validated against human labels before it gates anything, per the roadmap.
    """

    def __init__(
        self,
        score_fn: ScoreFn,
        *,
        tolerance: float = 0.15,
        label_key: str = "label_score",
        name: str = "judge_calibration",
    ) -> None:
        if not 0.0 <= tolerance <= 1.0:
            raise ValueError("tolerance must be within 0..1")
        self._score_fn = score_fn
        self._tolerance = tolerance
        self._label_key = label_key
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def _label(self, case: EvaluationCase) -> float | None:
        expected = case.expected
        if isinstance(expected, dict) and self._label_key in expected:
            return float(expected[self._label_key])
        if self._label_key in case.attributes:
            return float(case.attributes[self._label_key])
        return None

    def evaluate(
        self,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        label = self._label(case)
        if label is None:
            score = EvaluationScore(
                name=self._name,
                value=0.0,
                passed=False,
                threshold=None,
                reason=f"case has no human label under {self._label_key!r}",
            )
            return EvaluationResult(
                case_id=case.case_id,
                evaluator=self._name,
                scores=(score,),
                passed=False,
                duration_ms=(time.perf_counter() - started) * 1000,
            )
        judged = min(1.0, max(0.0, float(self._score_fn(case, evidence).value)))
        delta = abs(judged - label)
        passed = delta <= self._tolerance
        score = EvaluationScore(
            name=self._name,
            # A perfect agreement scores 1.0 and degrades linearly with the gap.
            value=max(0.0, 1.0 - delta),
            passed=passed,
            threshold=1.0 - self._tolerance,
            reason=(
                f"judge {judged:.2f} vs label {label:.2f} (|Δ|={delta:.2f}) "
                f"{'within' if passed else 'exceeds'} tolerance {self._tolerance:.2f}"
            ),
            attributes={"judge_value": judged, "label_score": label, "delta": delta},
        )
        return EvaluationResult(
            case_id=case.case_id,
            evaluator=self._name,
            scores=(score,),
            passed=passed,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
