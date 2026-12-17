"""Suite-level JUnit, Markdown, and JSON reports."""

from __future__ import annotations

import json
from xml.etree.ElementTree import Element, fromstring, tostring

from agentic_harness.governance.evaluation import SuiteResult, render_junit


def render_suite_junit(result: SuiteResult) -> str:
    """Render one JUnit testsuites document with one child per run."""

    root = Element(
        "testsuites",
        {
            "name": result.suite,
            "tests": str(result.summary.total_evaluations),
            "failures": str(result.summary.failed_evaluations),
        },
    )
    for run in result.runs:
        root.append(fromstring(render_junit(run)))
    return tostring(root, encoding="unicode")


def render_suite_markdown(result: SuiteResult) -> str:
    """Render a concise human-readable suite summary."""

    status = "PASSED" if result.passed else "FAILED"
    lines = [
        f"# Evaluation suite: {result.suite} — {status}",
        "",
        f"- Runs: {result.summary.passed_runs}/{result.summary.total_runs} passed",
        (
            f"- Evaluations: {result.summary.passed_evaluations}/"
            f"{result.summary.total_evaluations} passed"
        ),
        f"- Mean score: {result.summary.mean_score:.4f}",
        "",
        "| Run | Dataset | Gate | Evaluations |",
        "|---|---|---|---|",
    ]
    for run in result.runs:
        gate = "n/a"
        if run.budget_check is not None:
            gate = "passed" if run.budget_check.passed else "failed"
        lines.append(
            f"| {run.run_id} | {run.dataset.name}:{run.dataset.version} | {gate} | "
            f"{run.summary.passed_evaluations}/{run.summary.total_evaluations} |"
        )
    if result.failed_run_ids:
        lines.extend(["", "## Failed runs", ""])
        lines.extend(f"- {run_id}" for run_id in result.failed_run_ids)
    return "\n".join(lines) + "\n"


def render_suite_json(result: SuiteResult, *, indent: int | None = 2) -> str:
    """Render the complete suite result as stable machine-readable JSON."""

    return json.dumps(result.model_dump(mode="json"), indent=indent, sort_keys=True)


__all__ = ["render_suite_json", "render_suite_junit", "render_suite_markdown"]
