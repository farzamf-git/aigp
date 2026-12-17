"""Tests for the reusable CI gate: reports, compatibility, and exit codes."""

from xml.etree.ElementTree import fromstring

from agentic_harness.governance.evaluation import (
    EvaluationRunner,
    InMemoryDataset,
    InMemoryTrajectories,
    RegressionBudget,
    StructuredMatchEvaluator,
    evaluation_run_from_bedrock_job,
    run_suite,
)
from agentic_harness.governance.evaluation.models import (
    DatasetManifest,
    EvaluationCase,
    TrajectoryEvidence,
)
from agentic_harness_delivery.ci import (
    gate_exit_code,
    render_suite_junit,
    render_suite_markdown,
    run_gate,
    write_reports,
)


def _offline_run(case_id, *, output, expected, budget=None):
    manifest = DatasetManifest(name=case_id, version="v1", case_ids=(case_id,))
    dataset = InMemoryDataset(
        manifest, (EvaluationCase(case_id=case_id, input={}, expected=expected),)
    )
    trajectories = InMemoryTrajectories((TrajectoryEvidence(case_id=case_id, output=output),))
    return EvaluationRunner((StructuredMatchEvaluator(),)).run(
        dataset, trajectories, budget=budget, enforce_budget=False
    )


def _passing_suite():
    runs = [
        _offline_run("a", output={"x": 1}, expected={"x": 1}, budget=RegressionBudget()),
        evaluation_run_from_bedrock_job(
            {"metrics": {"accuracy": 0.95}},
            job_name="native-quality",
            thresholds={"accuracy": 0.9},
            budget=RegressionBudget(min_mean_score=0.9),
        ),
    ]
    return run_suite(runs, suite="all")


def _failing_suite():
    bad = _offline_run("b", output={"y": 9}, expected={"y": 2}, budget=RegressionBudget())
    return run_suite([bad], suite="all", enforce=False)


# --- reports -------------------------------------------------------------------


def test_suite_junit_wraps_one_testsuite_per_run():
    xml = render_suite_junit(_passing_suite())
    root = fromstring(xml)
    assert root.tag == "testsuites"
    assert len(root.findall("testsuite")) == 2


def test_suite_markdown_lists_each_run():
    md = render_suite_markdown(_passing_suite())
    assert "PASSED" in md
    assert "native-quality" in md


def test_suite_markdown_marks_failure():
    md = render_suite_markdown(_failing_suite())
    assert "FAILED" in md
    assert "## Failed runs" in md


# --- gate ----------------------------------------------------------------------


def test_run_gate_writes_reports_and_returns_zero_on_pass(tmp_path):
    code = run_gate(_passing_suite(), output_dir=tmp_path)
    assert code == 0
    assert (tmp_path / "suite.xml").exists()
    assert (tmp_path / "suite.md").exists()
    assert (tmp_path / "suite.json").exists()


def test_run_gate_returns_one_on_failure(tmp_path):
    assert run_gate(_failing_suite(), output_dir=tmp_path) == 1


def test_gate_exit_code_respects_no_enforce():
    assert gate_exit_code(_failing_suite(), enforce=False) == 0


def test_write_reports_returns_paths(tmp_path):
    paths = write_reports(_passing_suite(), tmp_path)
    assert set(paths) == {"junit", "markdown", "json"}
