"""Aggregate many evaluation runs into one gated suite result.

A *suite* is an ordered collection of completed :class:`EvaluationRun`s — whether
each run came from the in-process :class:`EvaluationRunner` over an offline bundle
or was normalized from an AWS-native evaluation job (AgentCore batch evaluation
or Bedrock model-evaluation job). The suite applies one rolled-up gate: it passes
only when every run passed its own regression budget.

This keeps the gate uniform across offline and AWS-native runs — a CI driver
builds ``EvaluationRun``s however it likes and hands them here for a single
pass/fail decision and aggregate summary.
"""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import Field

from agentic_harness.governance.evaluation.contracts.models import EvaluationRun
from agentic_harness.shared.contracts import ImmutableSchema


class SuiteSummary(ImmutableSchema):
    """Aggregate counts across every run in a suite."""

    total_runs: int = Field(ge=0)
    passed_runs: int = Field(ge=0)
    failed_runs: int = Field(ge=0)
    total_evaluations: int = Field(ge=0)
    passed_evaluations: int = Field(ge=0)
    failed_evaluations: int = Field(ge=0)
    mean_score: float = Field(ge=0.0, le=1.0)


class SuiteResult(ImmutableSchema):
    """The gated outcome of running a suite of evaluation runs."""

    suite: str = Field(min_length=1)
    runs: tuple[EvaluationRun, ...]
    summary: SuiteSummary
    passed: bool
    failed_run_ids: tuple[str, ...] = ()
    attributes: dict[str, object] = Field(default_factory=dict)


def _run_passed(run: EvaluationRun) -> bool:
    """A run passes if it was gated and held, or was not gated but had no failures.

    A run with a ``budget_check`` is authoritative; without one, fall back to
    "no failed evaluations" so an ungated run still contributes a sensible signal.
    """
    if run.budget_check is not None:
        return run.budget_check.passed
    return run.summary.failed_evaluations == 0


def summarize_suite(runs: Iterable[EvaluationRun]) -> SuiteSummary:
    """Roll up run- and evaluation-level counts across a suite."""
    run_list = tuple(runs)
    passed_runs = sum(_run_passed(run) for run in run_list)
    total_evals = sum(run.summary.total_evaluations for run in run_list)
    passed_evals = sum(run.summary.passed_evaluations for run in run_list)
    # Evaluation-count-weighted mean score, so larger runs weigh proportionally.
    weighted = sum(run.summary.mean_score * run.summary.total_evaluations for run in run_list)
    return SuiteSummary(
        total_runs=len(run_list),
        passed_runs=passed_runs,
        failed_runs=len(run_list) - passed_runs,
        total_evaluations=total_evals,
        passed_evaluations=passed_evals,
        failed_evaluations=total_evals - passed_evals,
        mean_score=(weighted / total_evals) if total_evals else 0.0,
    )


class SuiteExceeded(RuntimeError):
    """Raised when an enforced suite has one or more failed runs."""

    def __init__(self, result: SuiteResult) -> None:
        self.result = result
        super().__init__(
            f"evaluation suite {result.suite!r} failed: "
            f"{result.summary.failed_runs}/{result.summary.total_runs} run(s) failed "
            f"({', '.join(result.failed_run_ids)})"
        )


def run_suite(
    runs: Iterable[EvaluationRun],
    *,
    suite: str = "suite",
    enforce: bool = True,
    attributes: dict[str, object] | None = None,
) -> SuiteResult:
    """Aggregate completed runs into a gated :class:`SuiteResult`.

    The runs are already complete (each carries its own ``budget_check``); this
    only aggregates and gates. When ``enforce`` is True and any run failed, it
    raises :class:`SuiteExceeded` *after* building the result, so a caller can
    still inspect ``exc.result`` and emit reports.
    """
    run_list = tuple(runs)
    summary = summarize_suite(run_list)
    failed_ids = tuple(run.run_id for run in run_list if not _run_passed(run))
    result = SuiteResult(
        suite=suite,
        runs=run_list,
        summary=summary,
        passed=not failed_ids,
        failed_run_ids=failed_ids,
        attributes=attributes or {},
    )
    if enforce and failed_ids:
        raise SuiteExceeded(result)
    return result
