"""Probe the local gate without launching application servers or installing tools."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("aigp_local_ci", ROOT / "tools/local_ci.py")
ci = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci
SPEC.loader.exec_module(ci)


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "fixture"
    root.mkdir()
    subprocess.run(("git", "init", "-q", str(root)), check=True)
    (root / "source.txt").write_text("reviewed source\n")
    subprocess.run(("git", "add", "source.txt"), cwd=root, check=True)
    subprocess.run(
        (
            "git",
            "-c",
            "user.name=Validator Test",
            "-c",
            "user.email=validator@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixture",
        ),
        cwd=root,
        check=True,
    )
    return root, tmp_path / "evidence"


def test_plan_preserves_all_previous_gates_with_one_browser_process(tmp_path):
    plan = ci.validation_plan(ROOT, tmp_path)
    by_name = {step.name: step for step in plan}
    assert len(plan) == 16
    assert by_name["release"].argv[-2:] == ("tools/release.py", "check")
    assert by_name["fresh-clone"].argv[-4:-1] == ("tools/release.py", "fresh-clone", "--output")
    assert by_name["check-cfn"].argv[-2:] == ("python", "tools/check_cfn.py")
    assert "check-cfn" in by_name["sdk-build"].requires
    assert by_name["secret-scan"].argv == (sys.executable, "scripts/check_secrets.py")
    assert "secret-scan" in by_name["lint"].requires
    assert by_name["python-environment"].argv[-1] == "--check"
    assert by_name["web-dependencies"].argv == ("npm", "ls", "--all")
    assert by_name["sdk-tests"].argv[-1] == "-q"
    assert by_name["api-and-architecture"].argv[-3:] == (
        "apps/console/api/tests",
        "tests/architecture",
        "-q",
    )
    for name in ("sdk-tests", "api-and-architecture"):  # timings for tools/ci-test-durations.json
        assert f"--junitxml={tmp_path / f'{name}.junit.xml'}" in by_name[name].argv
        assert "junit_family=xunit1" in by_name[name].argv
    assert "--all-packages" in by_name["sdk-build"].argv
    assert "--no-sources" in by_name["sdk-build"].argv
    assert by_name["detached-signature-verifier"].argv == ("go", "test", "-mod=readonly", "./...")
    browser = [step for step in plan if "test:e2e" in step.argv]
    assert len(browser) == 1
    assert browser[0].argv[-2:] == ("--project=desktop", "--project=narrow")
    assert all(step.argv[0] in {"uv", "npm", "go", sys.executable} for step in plan)
    assert not any("ci" in step.argv or "install" in step.argv for step in plan)
    assert all("sync" not in step.argv or "--check" in step.argv for step in plan)


def test_failed_step_preserves_log_and_skips_its_dependent(repository):
    root, output = repository
    baseline = ci.source_snapshot(root)
    plan = (
        ci.Step(
            "failure",
            (sys.executable, "-c", "print('controlled failure'); raise SystemExit(7)"),
            root,
        ),
        ci.Step(
            "dependent",
            (sys.executable, "-c", "raise RuntimeError('must not run')"),
            root,
            ("failure",),
        ),
    )
    result = ci.run_plan(
        plan, root, output, dict(os.environ), workers=2, timeout=5, baseline=baseline
    )
    assert result["passed"] is False
    assert result["steps"][0]["exit_code"] == 7
    assert result["steps"][1]["status"] == "skipped"
    assert "controlled failure" in (output / "failure.log").read_text()
    assert not (output / "dependent.log").exists()
    assert result["source_end"] == baseline


def test_dirty_source_rejects_before_any_command_and_writes_failure_report(repository, monkeypatch):
    root, output = repository
    (root / "source.txt").write_text("unreviewed\n")
    monkeypatch.setattr(
        ci, "run_step", lambda *args: pytest.fail("dirty source executed a command")
    )
    assert ci.main(["--root", str(root), "--output", str(output)]) == 1
    report = json.loads((output / "report.json").read_text())
    assert report["passed"] is False and report["steps"] == []
    assert "dirty" in report["error"]


def test_source_changes_during_a_successful_command_fail_the_gate(repository):
    root, output = repository
    baseline = ci.source_snapshot(root)
    step = ci.Step(
        "changes-source",
        (
            sys.executable,
            "-c",
            "from pathlib import Path; Path('source.txt').write_text('changed')",
        ),
        root,
    )
    result = ci.run_plan(
        (step,), root, output, dict(os.environ), workers=1, timeout=5, baseline=baseline
    )
    assert result["steps"][0]["status"] == "passed"
    assert result["passed"] is False
    assert result["source_errors"]
    assert result["source_end"] is None


def test_assume_unchanged_flag_cannot_hide_source_byte_changes(repository):
    root, _ = repository
    subprocess.run(
        ("git", "update-index", "--assume-unchanged", "source.txt"), cwd=root, check=True
    )
    (root / "source.txt").write_text("hidden unreviewed bytes\n")
    assert ci.git(root, "status", "--porcelain") == b""
    with pytest.raises(ValueError, match="source bytes changed"):
        ci.source_snapshot(root)


def test_step_timeout_is_a_failure_with_preserved_output(repository):
    root, output = repository
    output.mkdir()
    start = time.monotonic()
    step = ci.Step(
        "timeout",
        (sys.executable, "-u", "-c", "import time; print('started'); time.sleep(10)"),
        root,
    )
    result = ci.run_step(step, output, dict(os.environ), timeout=1)
    assert result["status"] == "timed_out"
    assert time.monotonic() - start < 8
    assert "started" in (output / "timeout.log").read_text()


def test_controlled_environment_drops_operator_credentials_and_hosted_targets(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("AWS_PROFILE", "operator-identity")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "controlled-test-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "controlled-test-secret")
    monkeypatch.setenv("AIGP_CONSOLE_HOSTED_URL", "https://example.invalid")
    environment = ci.validation_environment(tmp_path, offline=True)
    assert "AWS_PROFILE" not in environment
    assert environment["AWS_ACCESS_KEY_ID"] == "aigp-gate-fake-access-key"
    assert environment["AWS_SECRET_ACCESS_KEY"] == "aigp-gate-fake-secret-key"
    assert "AIGP_CONSOLE_HOSTED_URL" not in environment
    assert environment["AWS_EC2_METADATA_DISABLED"] == "true"
    assert environment["PYTHONFAULTHANDLER"] == "1"
    assert environment["AIGP_TEST_TIMEOUT_SECONDS"] == str(ci.TEST_TIMEOUT_SECONDS)
    assert Path(environment["AWS_SHARED_CREDENTIALS_FILE"]).read_text() == ""
    assert environment["UV_OFFLINE"] == "1" and environment["GOPROXY"] == "off"


def test_only_sdk_proof_can_warm_public_dependencies_without_cloud_credentials(
    repository, monkeypatch
):
    root, output = repository
    output.mkdir()
    monkeypatch.setenv("AWS_PROFILE", "operator-identity")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "controlled-test-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "controlled-test-secret")
    monkeypatch.setenv("AIGP_CONSOLE_URL", "https://example.invalid")
    environment = ci.validation_environment(output, offline=True)
    plan = ci.validation_plan(root, output)
    assert [step.name for step in plan if step.allow_public_dependency_bootstrap] == ["sdk-tests"]
    probe = (
        "import json, os; from pathlib import Path; "
        "print(json.dumps({"
        "'uv_offline': os.environ.get('UV_OFFLINE'), "
        "'goproxy': os.environ.get('GOPROXY'), "
        "'cloud_identity_present': 'AWS_PROFILE' in os.environ or "
        "os.environ['AWS_ACCESS_KEY_ID'] != 'aigp-gate-fake-access-key', "
        "'hosted_target_present': 'AIGP_CONSOLE_URL' in os.environ, "
        "'metadata_disabled': os.environ.get('AWS_EC2_METADATA_DISABLED'), "
        "'cloud_config': Path(os.environ['AWS_CONFIG_FILE']).read_text(), "
        "'cloud_credentials': Path(os.environ['AWS_SHARED_CREDENTIALS_FILE']).read_text()"
        "}))"
    )
    by_name = {step.name: step for step in plan}
    for name, expected_offline in (("sdk-tests", "0"), ("api-and-architecture", "1")):
        step = replace(by_name[name], argv=(sys.executable, "-c", probe), cwd=root)
        result = ci.run_step(step, output, environment, timeout=5)
        assert result["status"] == "passed"
        assert result["public_dependency_bootstrap"] is (name == "sdk-tests")
        observed = json.loads((output / f"{name}.log").read_text())
        assert observed == {
            "uv_offline": expected_offline,
            "goproxy": "off",
            "cloud_identity_present": False,
            "hosted_target_present": False,
            "metadata_disabled": "true",
            "cloud_config": "",
            "cloud_credentials": "",
        }
    assert environment["UV_OFFLINE"] == "1"  # Per-step override never leaks to another gate.


def test_existing_evidence_cannot_be_overwritten(repository):
    root, output = repository
    output.mkdir()
    marker = output / "report.json"
    marker.write_text("original evidence")
    with pytest.raises(SystemExit) as rejected:
        ci.main(["--root", str(root), "--output", str(output)])
    assert rejected.value.code == 2
    assert marker.read_text() == "original evidence"


def test_installed_web_inventory_requires_exact_locked_versions(tmp_path):
    package = tmp_path / "node_modules/sample/package.json"
    package.parent.mkdir(parents=True)
    package.write_text(json.dumps({"version": "1.2.3"}))
    (tmp_path / "package-lock.json").write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "sample-web"},
                    "node_modules/sample": {"version": "1.2.3"},
                    "node_modules/optional": {"version": "1.2.3", "optional": True},
                }
            }
        )
    )
    assert ci.check_web_lock(tmp_path) == {"verified_packages": 1, "absent_optional_packages": 1}
    package.write_text(json.dumps({"version": "1.2.4"}))
    with pytest.raises(ValueError, match="differs from package-lock"):
        ci.check_web_lock(tmp_path)


def test_interrupt_cancels_own_work_and_keeps_a_failure_result(repository, monkeypatch):
    root, output = repository
    baseline = ci.source_snapshot(root)
    monkeypatch.setattr(
        ci, "wait", lambda *args, **kwargs: (_ for _ in ()).throw(KeyboardInterrupt())
    )
    step = ci.Step("interrupted", (sys.executable, "-c", "import time; time.sleep(10)"), root)
    start = time.monotonic()
    result = ci.run_plan(
        (step,), root, output, dict(os.environ), workers=1, timeout=15, baseline=baseline
    )
    assert not result["passed"]
    assert result["steps"][0]["status"] == "cancelled"
    assert result["source_end"] == baseline
    assert "interrupted" in result["source_errors"][0]
    assert time.monotonic() - start < 8


@pytest.mark.finding("F9.3")
def test_report_is_kept_under_build_gate_by_time_and_commit(tmp_path):
    report = tmp_path / "report.json"
    report.write_text('{"passed": true}\n')
    kept = ci.keep_report(tmp_path, report, "0123456789abcdef")
    assert kept.read_text() == report.read_text()
    assert kept.parent.parent == tmp_path / "build/gate"
    assert kept.parent.name.endswith("-0123456789ab")
    assert ci.keep_report(tmp_path, report, None).parent.name.endswith("-unknown")
