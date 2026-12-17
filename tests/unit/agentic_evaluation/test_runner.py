"""Focused tests for run aggregation and regression gates."""

from datetime import UTC, datetime

import pytest

from agentic_harness.governance.evaluation import (
    DatasetManifest,
    EvaluationCase,
    EvaluationRunner,
    ExactMatchEvaluator,
    InMemoryDataset,
    InMemoryResultSink,
    InMemoryTrajectories,
    RegressionBudget,
    RegressionBudgetExceeded,
    RunSummary,
    TrajectoryEvidence,
)


def _dataset_and_evidence(output: str = "approved"):
    dataset = InMemoryDataset(
        DatasetManifest(name="decisions", version="v1", case_ids=("c1",)),
        [EvaluationCase(case_id="c1", input={"risk": "low"}, expected="approved")],
    )
    evidence = InMemoryTrajectories(
        [
            TrajectoryEvidence(
                case_id="c1",
                output=output,
                latency_ms=50,
                input_tokens=10,
                output_tokens=5,
            )
        ]
    )
    return dataset, evidence


def test_runner_aggregates_and_publishes_run():
    dataset, evidence = _dataset_and_evidence()
    sink = InMemoryResultSink()
    instant = datetime(2026, 1, 1, tzinfo=UTC)
    run = EvaluationRunner(
        [ExactMatchEvaluator()],
        sinks=[sink],
        clock=lambda: instant,
        run_id_factory=lambda: "run-1",
    ).run(dataset, evidence)

    assert run.run_id == "run-1"
    assert run.summary.total_cases == 1
    assert run.summary.pass_rate == 1.0
    assert run.summary.mean_latency_ms == 50
    assert run.summary.mean_tokens == 15
    assert sink.runs == [run]


def test_budget_failure_is_published_before_exception():
    dataset, evidence = _dataset_and_evidence(output="declined")
    sink = InMemoryResultSink()
    runner = EvaluationRunner([ExactMatchEvaluator()], sinks=[sink])

    with pytest.raises(RegressionBudgetExceeded) as caught:
        runner.run(
            dataset,
            evidence,
            budget=RegressionBudget(max_failure_rate=0, min_mean_score=1),
        )

    assert sink.runs == [caught.value.run]
    assert caught.value.run.budget_check is not None
    assert not caught.value.run.budget_check.passed
    assert len(caught.value.run.budget_check.violations) == 2


def test_baseline_relative_latency_and_token_budgets():
    dataset, evidence = _dataset_and_evidence()
    baseline = RunSummary(
        total_cases=1,
        total_evaluations=1,
        passed_evaluations=1,
        failed_evaluations=0,
        pass_rate=1,
        mean_score=1,
        mean_latency_ms=40,
        mean_tokens=10,
    )
    budget = RegressionBudget(
        max_failure_rate=0,
        min_mean_score=1,
        max_latency_regression_percent=20,
        max_token_regression_percent=20,
    )
    run = EvaluationRunner([ExactMatchEvaluator()]).run(
        dataset,
        evidence,
        budget=budget,
        baseline=baseline,
        enforce_budget=False,
    )
    assert run.budget_check is not None
    assert not run.budget_check.passed
    assert any("latency" in item for item in run.budget_check.violations)
    assert any("tokens" in item for item in run.budget_check.violations)


def test_evaluator_exception_becomes_failed_result():
    class BrokenEvaluator:
        name = "broken"

        def evaluate(self, case, evidence):
            raise RuntimeError("judge unavailable")

    dataset, evidence = _dataset_and_evidence()
    run = EvaluationRunner([BrokenEvaluator()]).run(dataset, evidence)
    assert not run.results[0].passed
    assert run.results[0].error == "RuntimeError: judge unavailable"


def test_runner_rejects_mismatched_evidence_case():
    dataset, _ = _dataset_and_evidence()

    class WrongTrajectory:
        def evidence_for(self, case):
            return TrajectoryEvidence(case_id="wrong")

    with pytest.raises(ValueError, match="does not match"):
        EvaluationRunner([ExactMatchEvaluator()]).run(dataset, WrongTrajectory())
