"""Tests for the injected LLM-as-judge and human-label calibration evaluators."""

import pytest

from agentic_harness.governance.evaluation import (
    CalibrationEvaluator,
    EvaluationCase,
    EvaluationRunner,
    InMemoryDataset,
    InMemoryTrajectories,
    JudgeVerdict,
    LlmJudgeEvaluator,
    TrajectoryEvidence,
)
from agentic_harness.governance.evaluation.models import DatasetManifest


def _case(case_id="c1", expected=None):
    return EvaluationCase(case_id=case_id, input={}, expected=expected)


def _evidence(case_id="c1", output="answer"):
    return TrajectoryEvidence(case_id=case_id, output=output)


def test_llm_judge_passes_at_or_above_threshold():
    judge = LlmJudgeEvaluator(
        lambda case, evidence: JudgeVerdict(value=0.8, reason="clear and correct"),
        threshold=0.7,
    )
    result = judge.evaluate(_case(), _evidence())
    assert result.passed
    assert result.scores[0].value == pytest.approx(0.8)
    assert result.scores[0].threshold == pytest.approx(0.7)
    assert result.scores[0].reason == "clear and correct"


def test_llm_judge_fails_below_threshold():
    judge = LlmJudgeEvaluator(lambda case, evidence: JudgeVerdict(value=0.4), threshold=0.7)
    result = judge.evaluate(_case(), _evidence())
    assert not result.passed
    # A default reason is synthesized when the verdict omits one.
    assert "threshold" in result.scores[0].reason


def test_llm_judge_clamps_out_of_range_value():
    judge = LlmJudgeEvaluator(lambda case, evidence: JudgeVerdict(value=42.0), threshold=0.7)
    result = judge.evaluate(_case(), _evidence())
    assert result.scores[0].value == 1.0
    assert result.passed


def test_llm_judge_rejects_bad_threshold():
    with pytest.raises(ValueError, match="threshold"):
        LlmJudgeEvaluator(lambda case, evidence: JudgeVerdict(value=1.0), threshold=1.5)


def test_calibration_passes_within_tolerance():
    calib = CalibrationEvaluator(
        lambda case, evidence: JudgeVerdict(value=0.72),
        tolerance=0.15,
    )
    result = calib.evaluate(_case(expected={"label_score": 0.8}), _evidence())
    assert result.passed
    assert result.scores[0].attributes["delta"] == pytest.approx(0.08)


def test_calibration_fails_outside_tolerance():
    calib = CalibrationEvaluator(lambda case, evidence: JudgeVerdict(value=0.2), tolerance=0.15)
    result = calib.evaluate(_case(expected={"label_score": 0.9}), _evidence())
    assert not result.passed
    assert "exceeds" in result.scores[0].reason


def test_calibration_reads_label_from_attributes_fallback():
    calib = CalibrationEvaluator(lambda case, evidence: JudgeVerdict(value=0.5))
    case = EvaluationCase(case_id="c1", input={}, attributes={"label_score": 0.5})
    result = calib.evaluate(case, _evidence())
    assert result.passed


def test_calibration_fails_when_no_label_present():
    calib = CalibrationEvaluator(lambda case, evidence: JudgeVerdict(value=0.5))
    result = calib.evaluate(_case(expected={"other": 1}), _evidence())
    assert not result.passed
    assert "no human label" in result.scores[0].reason


def test_judge_runs_through_the_deterministic_runner():
    # The runner consumes the judge through the Evaluator protocol with no change.
    manifest = DatasetManifest(name="judge-suite", version="v1", case_ids=("c1",))
    dataset = InMemoryDataset(manifest, (_case(expected={"label_score": 0.9}),))
    trajectories = InMemoryTrajectories((_evidence(),))
    runner = EvaluationRunner(
        (
            LlmJudgeEvaluator(lambda case, evidence: JudgeVerdict(value=0.95), threshold=0.7),
            CalibrationEvaluator(lambda case, evidence: JudgeVerdict(value=0.95), tolerance=0.1),
        )
    )
    run = runner.run(dataset, trajectories)
    assert run.summary.total_evaluations == 2
    assert run.summary.passed_evaluations == 2


def test_judge_exception_becomes_failed_result_not_crash():
    def _boom(case, evidence):
        raise RuntimeError("model unavailable")

    manifest = DatasetManifest(name="judge-suite", version="v1", case_ids=("c1",))
    dataset = InMemoryDataset(manifest, (_case(),))
    trajectories = InMemoryTrajectories((_evidence(),))
    run = EvaluationRunner((LlmJudgeEvaluator(_boom),)).run(dataset, trajectories)
    assert run.summary.failed_evaluations == 1
    assert run.results[0].error is not None
