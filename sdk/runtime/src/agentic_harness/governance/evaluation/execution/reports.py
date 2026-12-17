"""Portable JSON, JUnit XML, and Markdown evaluation reports."""

from __future__ import annotations

import json
from xml.etree.ElementTree import Element, SubElement, tostring

from agentic_harness.governance.evaluation.contracts.models import EvaluationRun


def render_json(run: EvaluationRun, *, indent: int | None = 2) -> str:
    """Render the complete run as stable machine-readable JSON."""
    return json.dumps(run.model_dump(mode="json"), indent=indent, sort_keys=True)


def render_junit(run: EvaluationRun) -> str:
    """Render one JUnit testcase per case/evaluator result."""
    suite = Element(
        "testsuite",
        {
            "name": f"{run.dataset.name}:{run.dataset.version}",
            "tests": str(run.summary.total_evaluations),
            "failures": str(run.summary.failed_evaluations),
            "timestamp": run.started_at.isoformat(),
        },
    )
    for result in run.results:
        case = SubElement(
            suite,
            "testcase",
            {
                "classname": run.dataset.name,
                "name": f"{result.case_id}::{result.evaluator}",
                "time": f"{result.duration_ms / 1000:.6f}",
            },
        )
        if not result.passed:
            message = result.error or "; ".join(
                score.reason or score.name for score in result.scores if not score.passed
            )
            failure = SubElement(case, "failure", {"message": message})
            failure.text = message
    return tostring(suite, encoding="unicode")


def render_markdown(run: EvaluationRun) -> str:
    """Render a concise human-readable run summary."""
    budget = "not checked"
    if run.budget_check is not None:
        budget = "passed" if run.budget_check.passed else "failed"
    lines = [
        f"# Evaluation: {run.dataset.name} {run.dataset.version}",
        "",
        f"- Run: `{run.run_id}`",
        f"- Cases: {run.summary.total_cases}",
        (f"- Evaluations: {run.summary.passed_evaluations}/{run.summary.total_evaluations} passed"),
        f"- Mean score: {run.summary.mean_score:.4f}",
        f"- Mean latency: {run.summary.mean_latency_ms:.2f} ms",
        f"- Mean tokens: {run.summary.mean_tokens:.2f}",
        f"- Regression budget: {budget}",
    ]
    failures = [result for result in run.results if not result.passed]
    if failures:
        lines.extend(["", "## Failures", "", "| Case | Evaluator | Reason |", "|---|---|---|"])
        for result in failures:
            reason = result.error or "; ".join(
                score.reason or score.name for score in result.scores if not score.passed
            )
            escaped_reason = reason.replace("|", "\\|")
            lines.append(f"| {result.case_id} | {result.evaluator} | {escaped_reason} |")
    if run.budget_check and run.budget_check.violations:
        lines.extend(["", "## Budget violations", ""])
        lines.extend(f"- {violation}" for violation in run.budget_check.violations)
    return "\n".join(lines) + "\n"
