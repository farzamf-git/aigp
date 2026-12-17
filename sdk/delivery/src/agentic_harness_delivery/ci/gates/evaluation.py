"""Evaluation report emission and process-exit gating."""

from __future__ import annotations

from pathlib import Path

from agentic_harness.governance.evaluation import SuiteResult
from agentic_harness_delivery.ci.evidence.reports import (
    render_suite_json,
    render_suite_junit,
    render_suite_markdown,
)

JUNIT_FILENAME = "suite.xml"
MARKDOWN_FILENAME = "suite.md"
JSON_FILENAME = "suite.json"


def write_reports(result: SuiteResult, output_dir: str | Path) -> dict[str, Path]:
    """Write suite.xml, suite.md, and suite.json and return their paths."""

    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "junit": directory / JUNIT_FILENAME,
        "markdown": directory / MARKDOWN_FILENAME,
        "json": directory / JSON_FILENAME,
    }
    paths["junit"].write_text(render_suite_junit(result) + "\n", encoding="utf-8")
    paths["markdown"].write_text(render_suite_markdown(result), encoding="utf-8")
    paths["json"].write_text(render_suite_json(result) + "\n", encoding="utf-8")
    return paths


def gate_exit_code(result: SuiteResult, *, enforce: bool = True) -> int:
    """Return zero when the suite passed or when this stage is advisory."""

    if not enforce:
        return 0
    return 0 if result.passed else 1


def run_gate(
    result: SuiteResult,
    *,
    output_dir: str | Path,
    enforce: bool = True,
) -> int:
    """Write suite reports and return the authoritative CI exit code."""

    write_reports(result, output_dir)
    return gate_exit_code(result, enforce=enforce)


__all__ = [
    "JSON_FILENAME",
    "JUNIT_FILENAME",
    "MARKDOWN_FILENAME",
    "gate_exit_code",
    "run_gate",
    "write_reports",
]
