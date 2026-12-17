"""Normalize AWS-native evaluation results into the portable EvaluationRun shape.

Amazon Bedrock model-evaluation jobs (``CreateEvaluationJob``) and Amazon Bedrock
AgentCore batch evaluations are trace-driven, run-to-completion jobs
that produce per-metric or per-evaluator scores. These functions map a *completed*
job's scores into the same :class:`EvaluationRun` / :class:`RunSummary` /
:class:`BudgetCheck` model the in-process runner produces, so the suite gate and
reports treat native and offline runs identically.

The functions are pure and defensive: they read a small set of well-known score
fields from a result mapping the host already fetched (this package never calls
AWS), tolerate missing/extra keys, and never raise on a malformed result — an
unreadable score becomes a failed evaluation, not an exception. The exact nested
service shapes stay owned by the host; only the normalized score list is read.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agentic_harness.governance.evaluation.contracts.models import (
    DatasetManifest,
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    EvaluationScore,
    RegressionBudget,
    TrajectoryEvidence,
    utc_now,
)
from agentic_harness.governance.evaluation.execution.runner import (
    check_regression_budget,
    summarize,
)


def _coerce_unit(value: Any) -> float | None:
    """Coerce a raw score into a 0..1 float, or None if not numeric."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return min(1.0, max(0.0, number))


def _score_from_metric(
    name: str,
    raw_value: Any,
    *,
    threshold: float | None,
) -> EvaluationScore:
    """Build one EvaluationScore from a native metric value + optional threshold."""
    value = _coerce_unit(raw_value)
    if value is None:
        return EvaluationScore(
            name=name,
            value=0.0,
            passed=False,
            reason=f"metric {name!r} was missing or non-numeric",
        )
    passed = value >= threshold if threshold is not None else True
    return EvaluationScore(
        name=name,
        value=value,
        passed=passed,
        threshold=threshold,
        reason=(
            f"{name}={value:.4f}"
            + (f" >= {threshold:.4f}" if threshold is not None and passed else "")
            + (f" < {threshold:.4f}" if threshold is not None and not passed else "")
        ),
    )


def evaluation_run_from_metrics(
    *,
    name: str,
    version: str,
    metrics: Mapping[str, Any],
    thresholds: Mapping[str, float] | None = None,
    source: str,
    budget: RegressionBudget | None = None,
    run_id: str,
    attributes: dict[str, Any] | None = None,
) -> EvaluationRun:
    """Normalize a flat metric map (name -> score) into a single-case EvaluationRun.

    This is the shared core both the Bedrock and AgentCore adapters build on: a
    completed native job is reduced to a per-metric score list under one synthetic
    case, then summarized and gated exactly like an offline run.
    """
    thresholds = thresholds or {}
    scores = tuple(
        _score_from_metric(metric, value, threshold=thresholds.get(metric))
        for metric, value in metrics.items()
    )
    case_id = f"{source}:{name}"
    result = EvaluationResult(
        case_id=case_id,
        evaluator=source,
        scores=scores
        or (EvaluationScore(name=source, value=0.0, passed=False, reason="no metrics"),),
        passed=bool(scores) and all(s.passed for s in scores),
        attributes=dict(attributes or {}),
    )
    case = EvaluationCase(case_id=case_id, input={}, tags=(source,))
    evidence = TrajectoryEvidence(case_id=case_id)
    summary = summarize((case,), (evidence,), (result,))
    check = check_regression_budget(summary, budget) if budget is not None else None
    now = utc_now()
    return EvaluationRun(
        run_id=run_id,
        dataset=DatasetManifest(name=name, version=version, source=source, tags=(source,)),
        started_at=now,
        completed_at=now,
        results=(result,),
        summary=summary,
        budget_check=check,
        attributes={"native_source": source, **(attributes or {})},
    )


def _bedrock_metrics(result: Mapping[str, Any]) -> dict[str, float | Any]:
    """Extract a flat metric map from a completed Bedrock evaluation-job result.

    Reads a caller-fetched, already-parsed result. Bedrock stores scores in S3;
    the host loads and hands us either a ``{"metrics": {...}}`` map or a list of
    ``{"metricName", "value"}`` entries. Both are supported defensively.
    """
    metrics = result.get("metrics")
    if isinstance(metrics, Mapping):
        return dict(metrics)
    scores = result.get("scores") or result.get("results")
    collected: dict[str, list[float]] = {}
    if isinstance(scores, Sequence):
        for entry in scores:
            if isinstance(entry, Mapping):
                nested = (entry.get("automatedEvaluationResult") or {}).get("scores")
                candidates = nested if isinstance(nested, Sequence) else (entry,)
                for candidate in candidates:
                    if not isinstance(candidate, Mapping):
                        continue
                    metric_name = candidate.get("metricName") or candidate.get("name")
                    raw = candidate.get("value", candidate.get("score", candidate.get("result")))
                    value = _coerce_unit(raw)
                    if metric_name is not None and value is not None:
                        collected.setdefault(str(metric_name), []).append(value)
    return {name: sum(values) / len(values) for name, values in collected.items() if values}


def evaluation_run_from_bedrock_job(
    result: Mapping[str, Any],
    *,
    job_name: str,
    version: str = "v1",
    thresholds: Mapping[str, float] | None = None,
    budget: RegressionBudget | None = None,
    run_id: str | None = None,
    attributes: dict[str, Any] | None = None,
) -> EvaluationRun:
    """Normalize a completed Bedrock model-evaluation job result into an EvaluationRun."""
    return evaluation_run_from_metrics(
        name=job_name,
        version=version,
        metrics=_bedrock_metrics(result),
        thresholds=thresholds,
        source="bedrock_evaluation",
        budget=budget,
        run_id=run_id or f"bedrock:{job_name}",
        attributes=attributes,
    )


def _agentcore_metrics(result: Mapping[str, Any]) -> dict[str, Any]:
    """Extract evaluator averages from a completed AgentCore batch evaluation."""
    summaries = (result.get("evaluationResults") or {}).get("evaluatorSummaries")
    if isinstance(summaries, Sequence):
        return {
            str(entry["evaluatorId"]): (entry.get("statistics") or {}).get("averageScore")
            for entry in summaries
            if isinstance(entry, Mapping) and entry.get("evaluatorId")
        }
    scores = result.get("evaluatorScores")
    if isinstance(scores, Mapping):
        return dict(scores)
    entries = result.get("evaluations") or result.get("results") or result.get("scores")
    flat: dict[str, Any] = {}
    if isinstance(entries, Sequence):
        for entry in entries:
            if isinstance(entry, Mapping):
                evaluator = entry.get("evaluator") or entry.get("name")
                if evaluator is not None:
                    flat[str(evaluator)] = entry.get("score", entry.get("value"))
    return flat


def evaluation_run_from_agentcore(
    result: Mapping[str, Any],
    *,
    evaluation_name: str,
    version: str = "v1",
    thresholds: Mapping[str, float] | None = None,
    budget: RegressionBudget | None = None,
    run_id: str | None = None,
    attributes: dict[str, Any] | None = None,
) -> EvaluationRun:
    """Normalize a completed AgentCore batch-evaluation result into an EvaluationRun."""
    return evaluation_run_from_metrics(
        name=evaluation_name,
        version=version,
        metrics=_agentcore_metrics(result),
        thresholds=thresholds,
        source="agentcore_evaluation",
        budget=budget,
        run_id=run_id or f"agentcore:{evaluation_name}",
        attributes=attributes,
    )
