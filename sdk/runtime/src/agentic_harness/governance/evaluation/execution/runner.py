"""Offline-first evaluation runner and regression-budget enforcement."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

from agentic_harness.governance.evaluation.contracts.models import (
    BudgetCheck,
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationScore,
    RegressionBudget,
    RunSummary,
    TrajectoryEvidence,
    utc_now,
)
from agentic_harness.governance.evaluation.contracts.protocols import (
    DatasetSource,
    Evaluator,
    ResultSink,
    TrajectorySource,
)
from agentic_harness.governance.evaluation.evidence.lifecycle import EvaluationEvidence
from agentic_harness.shared.contracts import SafeReference


class RegressionBudgetExceeded(RuntimeError):
    """Raised after sinks receive a completed run that failed its budget."""

    def __init__(self, run: EvaluationRun) -> None:
        self.run = run
        violations = run.budget_check.violations if run.budget_check else ()
        super().__init__("evaluation regression budget exceeded: " + "; ".join(violations))


def _percent_increase(current: float, baseline: float) -> float:
    if baseline == 0:
        return 0.0 if current == 0 else float("inf")
    return ((current - baseline) / baseline) * 100


def check_regression_budget(
    summary: RunSummary,
    budget: RegressionBudget,
    *,
    baseline: RunSummary | None = None,
) -> BudgetCheck:
    """Check absolute gates and optional regression limits."""
    violations: list[str] = []
    failure_rate = 1.0 - summary.pass_rate
    if failure_rate > budget.max_failure_rate:
        violations.append(f"failure rate {failure_rate:.4f} exceeds {budget.max_failure_rate:.4f}")
    if summary.mean_score < budget.min_mean_score:
        violations.append(
            f"mean score {summary.mean_score:.4f} is below {budget.min_mean_score:.4f}"
        )
    if baseline is not None:
        score_regression = baseline.mean_score - summary.mean_score
        if (
            budget.max_score_regression is not None
            and score_regression > budget.max_score_regression
        ):
            violations.append(
                f"mean score regressed by {score_regression:.4f}, "
                f"over {budget.max_score_regression:.4f}"
            )
        latency_increase = _percent_increase(summary.mean_latency_ms, baseline.mean_latency_ms)
        if (
            budget.max_latency_regression_percent is not None
            and latency_increase > budget.max_latency_regression_percent
        ):
            violations.append(
                f"mean latency increased by {latency_increase:.2f}%, "
                f"over {budget.max_latency_regression_percent:.2f}%"
            )
        token_increase = _percent_increase(summary.mean_tokens, baseline.mean_tokens)
        if (
            budget.max_token_regression_percent is not None
            and token_increase > budget.max_token_regression_percent
        ):
            violations.append(
                f"mean tokens increased by {token_increase:.2f}%, "
                f"over {budget.max_token_regression_percent:.2f}%"
            )
    return BudgetCheck(passed=not violations, violations=tuple(violations))


def summarize(
    cases: Iterable[EvaluationCase],
    evidence: Iterable[TrajectoryEvidence],
    results: Iterable[EvaluationResult],
) -> RunSummary:
    """Build stable aggregate metrics from materialized run records."""
    case_list = tuple(cases)
    evidence_list = tuple(evidence)
    result_list = tuple(results)
    score_values = [score.value for result in result_list for score in result.scores]
    passed = sum(result.passed for result in result_list)
    total = len(result_list)
    return RunSummary(
        total_cases=len(case_list),
        total_evaluations=total,
        passed_evaluations=passed,
        failed_evaluations=total - passed,
        pass_rate=passed / total if total else 1.0,
        mean_score=sum(score_values) / len(score_values) if score_values else 0.0,
        mean_latency_ms=(
            sum(item.latency_ms for item in evidence_list) / len(evidence_list)
            if evidence_list
            else 0.0
        ),
        mean_tokens=(
            sum(item.total_tokens for item in evidence_list) / len(evidence_list)
            if evidence_list
            else 0.0
        ),
    )


class EvaluationRunner:
    """Run evaluators over a dataset and normalized trajectory source."""

    def __init__(
        self,
        evaluators: Iterable[Evaluator],
        *,
        sinks: Iterable[ResultSink] = (),
        clock: Callable[[], datetime] = utc_now,
        run_id_factory: Callable[[], str] | None = None,
        evidence: EvaluationEvidence | None = None,
    ) -> None:
        self._evaluators = tuple(evaluators)
        if not self._evaluators:
            raise ValueError("at least one evaluator is required")
        self._sinks = tuple(sinks)
        self._clock = clock
        self._run_id_factory = run_id_factory or (lambda: str(uuid.uuid4()))
        self._evidence = evidence

    def run(
        self,
        dataset: DatasetSource,
        trajectories: TrajectorySource,
        *,
        budget: RegressionBudget | None = None,
        baseline: RunSummary | None = None,
        enforce_budget: bool = True,
        attributes: dict[str, Any] | None = None,
        evidence_references: tuple[SafeReference, ...] = (),
    ) -> EvaluationRun:
        """Evaluate all cases, publish the completed run, then enforce its gate."""
        started_at = self._clock()
        if self._evidence is not None:
            self._evidence.run_started(
                evaluator_count=len(self._evaluators),
                references=evidence_references,
            )
        cases = tuple(dataset.cases())
        evidence_items: list[TrajectoryEvidence] = []
        results: list[EvaluationResult] = []
        for case in cases:
            evidence = trajectories.evidence_for(case)
            if evidence.case_id != case.case_id:
                raise ValueError(
                    f"trajectory case_id {evidence.case_id!r} does not match {case.case_id!r}"
                )
            evidence_items.append(evidence)
            for evaluator in self._evaluators:
                result = self._safe_evaluate(evaluator, case, evidence)
                results.append(result)
                if self._evidence is not None:
                    self._evidence.result(
                        evaluator=result.evaluator,
                        passed=result.passed,
                        score_count=len(result.scores),
                        errored=result.error is not None,
                        references=evidence_references,
                    )

        summary = summarize(cases, evidence_items, results)
        check = check_regression_budget(summary, budget, baseline=baseline) if budget else None
        run = EvaluationRun(
            run_id=self._run_id_factory(),
            dataset=dataset.manifest(),
            started_at=started_at,
            completed_at=self._clock(),
            results=tuple(results),
            summary=summary,
            budget_check=check,
            attributes=attributes or {},
        )
        for sink in self._sinks:
            sink.write(run)
        if self._evidence is not None:
            self._evidence.run_completed(
                passed=summary.passed_evaluations,
                failed=summary.failed_evaluations,
                budget_passed=check.passed if check is not None else None,
                references=evidence_references,
            )
        if enforce_budget and check is not None and not check.passed:
            raise RegressionBudgetExceeded(run)
        return run

    @staticmethod
    def _safe_evaluate(
        evaluator: Evaluator,
        case: EvaluationCase,
        evidence: TrajectoryEvidence,
    ) -> EvaluationResult:
        started = time.perf_counter()
        try:
            return evaluator.evaluate(case, evidence)
        except Exception as error:  # noqa: BLE001 - one evaluator must not abort the matrix.
            name = getattr(evaluator, "name", type(evaluator).__name__)
            return EvaluationResult(
                case_id=case.case_id,
                evaluator=name,
                scores=(
                    EvaluationScore(
                        name="evaluator_error",
                        value=0.0,
                        passed=False,
                        reason="evaluator raised an exception",
                    ),
                ),
                passed=False,
                duration_ms=(time.perf_counter() - started) * 1000,
                error=f"{type(error).__name__}: {error}",
            )
