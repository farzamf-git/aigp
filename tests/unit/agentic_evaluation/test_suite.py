"""Tests for the suite aggregator and AWS-native result normalizers."""

import pytest

from agentic_harness.governance.evaluation import (
    EvaluationRunner,
    InMemoryDataset,
    InMemoryTrajectories,
    RegressionBudget,
    StructuredMatchEvaluator,
    SuiteExceeded,
    evaluation_run_from_agentcore,
    evaluation_run_from_bedrock_job,
    run_suite,
    summarize_suite,
)
from agentic_harness.governance.evaluation.models import (
    DatasetManifest,
    EvaluationCase,
    TrajectoryEvidence,
)


def _offline_run(case_id, *, output, expected, budget=None, enforce=False):
    manifest = DatasetManifest(name=case_id, version="v1", case_ids=(case_id,))
    dataset = InMemoryDataset(
        manifest, (EvaluationCase(case_id=case_id, input={}, expected=expected),)
    )
    trajectories = InMemoryTrajectories((TrajectoryEvidence(case_id=case_id, output=output),))
    return EvaluationRunner((StructuredMatchEvaluator(),)).run(
        dataset, trajectories, budget=budget, enforce_budget=enforce
    )


def test_suite_passes_when_all_runs_pass():
    runs = [
        _offline_run("a", output={"x": 1}, expected={"x": 1}, budget=RegressionBudget()),
        _offline_run("b", output={"y": 2}, expected={"y": 2}, budget=RegressionBudget()),
    ]
    result = run_suite(runs, suite="golden")
    assert result.passed
    assert result.summary.total_runs == 2
    assert result.summary.passed_runs == 2
    assert result.failed_run_ids == ()


def test_suite_fails_and_raises_when_a_run_fails():
    good = _offline_run("a", output={"x": 1}, expected={"x": 1}, budget=RegressionBudget())
    bad = _offline_run("b", output={"y": 9}, expected={"y": 2}, budget=RegressionBudget())
    with pytest.raises(SuiteExceeded) as exc:
        run_suite([good, bad], suite="golden", enforce=True)
    # The result is still inspectable after the raise.
    assert exc.value.result.passed is False
    assert bad.run_id in exc.value.result.failed_run_ids
    assert exc.value.result.summary.failed_runs == 1


def test_suite_no_enforce_returns_failed_result_without_raising():
    bad = _offline_run("b", output={"y": 9}, expected={"y": 2}, budget=RegressionBudget())
    result = run_suite([bad], suite="golden", enforce=False)
    assert not result.passed


def test_summarize_suite_weights_mean_score_by_evaluation_count():
    runs = [
        _offline_run("a", output={"x": 1}, expected={"x": 1}),
        _offline_run("b", output={"y": 9}, expected={"y": 2}),
    ]
    summary = summarize_suite(runs)
    assert summary.total_evaluations == 2
    assert summary.passed_evaluations == 1
    assert summary.mean_score == pytest.approx(0.5)


def test_bedrock_job_normalizes_metrics_map_and_gates():
    result = {"metrics": {"accuracy": 0.92, "coherence": 0.88}}
    run = evaluation_run_from_bedrock_job(
        result,
        job_name="consumer-quality",
        thresholds={"accuracy": 0.9, "coherence": 0.8},
        budget=RegressionBudget(max_failure_rate=0.0, min_mean_score=0.8),
    )
    assert run.attributes["native_source"] == "bedrock_evaluation"
    assert run.budget_check is not None and run.budget_check.passed
    assert run.summary.total_evaluations == 1


def test_bedrock_job_below_threshold_fails_gate():
    result = {"metrics": {"accuracy": 0.5}}
    run = evaluation_run_from_bedrock_job(
        result,
        job_name="consumer-quality",
        thresholds={"accuracy": 0.9},
        budget=RegressionBudget(max_failure_rate=0.0, min_mean_score=0.9),
    )
    assert run.budget_check is not None and not run.budget_check.passed


def test_bedrock_job_accepts_list_of_score_entries():
    result = {"scores": [{"metricName": "accuracy", "value": 0.95}]}
    run = evaluation_run_from_bedrock_job(result, job_name="j", thresholds={"accuracy": 0.9})
    assert run.results[0].scores[0].value == pytest.approx(0.95)
    assert run.results[0].scores[0].passed


def test_bedrock_job_averages_jsonl_automated_result_rows():
    result = {
        "results": [
            {
                "automatedEvaluationResult": {
                    "scores": [{"metricName": "Builtin.Correctness", "result": 0.8}]
                }
            },
            {
                "automatedEvaluationResult": {
                    "scores": [{"metricName": "Builtin.Correctness", "result": 1.0}]
                }
            },
        ]
    }
    run = evaluation_run_from_bedrock_job(result, job_name="j")
    assert run.results[0].scores[0].value == pytest.approx(0.9)


def test_agentcore_normalizes_evaluator_scores():
    result = {"evaluatorScores": {"helpfulness": 0.9, "correctness": 0.85}}
    run = evaluation_run_from_agentcore(
        result,
        evaluation_name="agent-quality",
        thresholds={"helpfulness": 0.8, "correctness": 0.8},
        budget=RegressionBudget(min_mean_score=0.8),
    )
    assert run.attributes["native_source"] == "agentcore_evaluation"
    assert run.budget_check is not None and run.budget_check.passed


def test_agentcore_accepts_list_entries_and_missing_metric_fails():
    result = {"evaluations": [{"evaluator": "toolcall", "score": None}]}
    run = evaluation_run_from_agentcore(result, evaluation_name="e", thresholds={"toolcall": 0.5})
    assert not run.results[0].scores[0].passed
    assert "missing or non-numeric" in run.results[0].scores[0].reason


def test_native_runs_aggregate_with_offline_runs_in_one_suite():
    offline = _offline_run("a", output={"x": 1}, expected={"x": 1}, budget=RegressionBudget())
    native = evaluation_run_from_bedrock_job(
        {"metrics": {"accuracy": 0.95}},
        job_name="j",
        thresholds={"accuracy": 0.9},
        budget=RegressionBudget(min_mean_score=0.9),
    )
    result = run_suite([offline, native], suite="all")
    assert result.passed
    assert result.summary.total_runs == 2
