"""Focused tests for portable report rendering."""

import json
from datetime import UTC, datetime
from xml.etree import ElementTree

from agentic_harness.governance.evaluation import (
    DatasetManifest,
    EvaluationResult,
    EvaluationRun,
    EvaluationScore,
    RunSummary,
    render_json,
    render_junit,
    render_markdown,
)


def _run() -> EvaluationRun:
    instant = datetime(2026, 1, 1, tzinfo=UTC)
    score = EvaluationScore(
        name="exact_match",
        value=0,
        passed=False,
        reason="value | differed",
    )
    result = EvaluationResult(
        case_id="c1",
        evaluator="exact_match",
        scores=(score,),
        passed=False,
    )
    return EvaluationRun(
        run_id="run-1",
        dataset=DatasetManifest(name="routing", version="v1"),
        started_at=instant,
        completed_at=instant,
        results=(result,),
        summary=RunSummary(
            total_cases=1,
            total_evaluations=1,
            passed_evaluations=0,
            failed_evaluations=1,
            pass_rate=0,
            mean_score=0,
            mean_latency_ms=10,
            mean_tokens=5,
        ),
    )


def test_json_report_is_machine_readable():
    payload = json.loads(render_json(_run()))
    assert payload["dataset"]["name"] == "routing"
    assert payload["results"][0]["passed"] is False


def test_junit_report_contains_failure():
    root = ElementTree.fromstring(render_junit(_run()))
    assert root.attrib["tests"] == "1"
    assert root.attrib["failures"] == "1"
    assert root.find("./testcase/failure") is not None


def test_markdown_report_is_concise_and_escapes_tables():
    report = render_markdown(_run())
    assert "# Evaluation: routing v1" in report
    assert "| c1 | exact_match | value \\| differed |" in report
