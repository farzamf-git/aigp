"""The gate seals AWS credentials and turns a hang into a failure with evidence.

Kept out of test_local_ci.py, which the demo hardening profile skips, so the gate always runs it.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("aigp_local_ci_watchdog", ROOT / "tools/local_ci.py")
ci = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ci
SPEC.loader.exec_module(ci)


def test_sealed_environment_never_reaches_a_real_credential_chain(tmp_path, monkeypatch):
    """A profile with a hanging credential_process (expired ada) is invisible to gate tests."""
    home = tmp_path / "home"
    (home / ".aws").mkdir(parents=True)
    marker = tmp_path / "credential-process-ran"
    (home / ".aws/config").write_text(
        f"[profile operator]\ncredential_process = /bin/sh -c 'touch {marker}; sleep 60'\n"
        f"[default]\ncredential_process = /bin/sh -c 'touch {marker}; sleep 60'\n"
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AWS_PROFILE", "operator")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(home / ".aws/config"))
    environment = ci.validation_environment(tmp_path, offline=True)
    probe = "import boto3; c = boto3.Session().get_credentials(); print(c.method, c.access_key)"
    start = time.monotonic()
    result = subprocess.run(
        (sys.executable, "-c", probe), env=environment, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["env", "aigp-gate-fake-access-key"]
    assert not marker.exists()
    assert time.monotonic() - start < 20


def test_step_alive_after_pytest_summary_dumps_stacks_and_fails(tmp_path):
    root = output = tmp_path
    lingering = (
        "import threading, time; "
        "threading.Thread(target=time.sleep, args=(60,), name='lingering').start(); "
        "print('1 passed in 0.01s', flush=True)"
    )
    start = time.monotonic()
    result = ci.run_step(
        ci.Step("linger", (sys.executable, "-c", lingering), root),
        output,
        {**os.environ, "PYTHONFAULTHANDLER": "1"},
        timeout=60,
        exit_grace=1,
    )
    assert result["status"] == "hung_after_summary"
    assert time.monotonic() - start < 20
    log = (output / "linger.log").read_text()
    assert "after the pytest summary" in log and "COMMAND" in log  # the process tree
    assert "most recent call first" in log  # faulthandler's thread stacks
    assert result["duration_seconds"] >= 1 and "active_seconds" in result


def test_output_before_the_summary_line_does_not_start_the_watchdog(tmp_path):
    root = output = tmp_path
    script = "import threading; print('3 passed in 0.10s', flush=True); print('still working', flush=True); threading.Event().wait(3)"
    result = ci.run_step(
        ci.Step("busy", (sys.executable, "-c", script), root),
        output,
        dict(os.environ),
        timeout=30,
        exit_grace=1,
    )
    assert result["status"] == "passed"


def test_per_test_timeout_dumps_stacks_and_exits(tmp_path):
    (tmp_path / "test_slow.py").write_text(
        "import threading\n\ndef test_slow():\n    threading.Event().wait(60)\n"
    )
    environment = {**os.environ, "AIGP_TEST_TIMEOUT_SECONDS": "1", "PYTHONPATH": str(ROOT)}
    start = time.monotonic()
    result = subprocess.run(
        (
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "conftest",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(tmp_path),
            "-c",
            os.devnull,
            str(tmp_path / "test_slow.py"),
        ),
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert time.monotonic() - start < 30
    assert "TIMEOUT test_slow.py::test_slow" in result.stderr
    assert "most recent call first" in result.stderr


def test_report_timing_shows_host_sleep_and_slowest_tests(tmp_path):
    def clock(now):
        return lambda: now

    assert "host_suspended_seconds" not in ci.timing(0, 0, clock(10), clock(10))
    slept = ci.timing(0, 0, clock(110), clock(10))  # 100 s of wall time the host spent asleep
    assert slept == {"duration_seconds": 110, "active_seconds": 10, "host_suspended_seconds": 100}
    junit = tmp_path / "a.junit.xml"
    junit.write_text(
        '<testsuite><testcase file="t.py" name="fast" time="0.1"/>'
        '<testcase file="t.py" name="slow" time="9.5"/></testsuite>'
    )
    assert ci.slowest_tests([junit], count=1) == [{"test": "t.py::slow", "seconds": 9.5}]


def test_report_counts_skipped_and_kit_skipped_tests(tmp_path):
    junit = tmp_path / "a.junit.xml"
    junit.write_text(
        '<testsuite><testcase name="a"><skipped message="onboarding-agent kit: x is at 1"/></testcase>'
        '<testcase name="b"><skipped message="no docker"/></testcase><testcase name="c"/></testsuite>'
    )
    assert ci.skipped_tests([junit, tmp_path / "missing.xml"]) == {"skipped": 2, "kit_skipped": 1}
