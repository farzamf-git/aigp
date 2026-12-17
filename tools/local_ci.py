#!/usr/bin/env python3
"""Run the complete local, controlled validation gate against one clean commit."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
import tomllib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_impact  # noqa: E402
import cloud_identity  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEST_CHUNKS = 10  # small pytest runs queued on the --jobs workers, so slow files spread out
TEST_TIMEOUT_SECONDS = 600  # per test; the root conftest.py reads AIGP_TEST_TIMEOUT_SECONDS
EXIT_GRACE_SECONDS = 60  # a step still alive this long after pytest's summary is hung
SUSPENDED_THRESHOLD_SECONDS = 5  # wall minus monotonic time above this: the host slept
# pytest's final line, e.g. "21 passed in 175.31s (0:02:55)" or "no tests ran in 0.40s".
PYTEST_SUMMARY = re.compile(
    rb"^=*\s*(?:no tests ran|\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected)\b)"
    rb".* in \d+(?:\.\d+)?s"
)


def junit(output: Path, name: str) -> tuple[str, ...]:
    """Per-file timings for ci_impact.refresh_durations; xunit1 records each test's file."""
    return (f"--junitxml={output / f'{name}.junit.xml'}", "-o", "junit_family=xunit1")


def utc() -> str:
    return datetime.now(UTC).isoformat()


def git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(("git", *args), cwd=root, stderr=subprocess.PIPE)


def source_snapshot(root: Path) -> dict:
    """Check actual indexed bytes, including files hidden by Git stat shortcuts."""
    head = git(root, "rev-parse", "HEAD").decode().strip()
    status = git(root, "status", "--porcelain=v1", "--untracked-files=normal").decode()
    if status:
        raise ValueError("Source is dirty; commit or preserve changes before validation.")
    algorithm = git(root, "rev-parse", "--show-object-format").decode().strip()
    fingerprint = hashlib.sha256()
    entries = git(root, "ls-files", "--stage", "-z").split(b"\0")
    count = 0
    for entry in entries:
        if not entry:
            continue
        header, name = entry.split(b"\t", 1)
        mode, expected, stage = header.decode().split()
        if stage != "0" or mode not in {"100644", "100755", "120000"}:
            raise ValueError("Validation requires ordinary committed files, without submodules.")
        path = root / os.fsdecode(name)
        if mode == "120000":
            if not path.is_symlink():
                raise ValueError(f"Committed symbolic link changed: {os.fsdecode(name)}")
            content = os.fsencode(os.readlink(path))
        else:
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Committed source file changed: {os.fsdecode(name)}")
            content = path.read_bytes()
            executable = bool(path.stat().st_mode & stat.S_IXUSR)
            if os.name != "nt" and executable != (mode == "100755"):
                raise ValueError(f"Committed source mode changed: {os.fsdecode(name)}")
        actual = hashlib.new(algorithm, f"blob {len(content)}\0".encode() + content).hexdigest()
        if actual != expected:
            raise ValueError(f"Committed source bytes changed: {os.fsdecode(name)}")
        fingerprint.update(name + b"\0" + mode.encode() + b"\0" + actual.encode() + b"\0")
        count += 1
    return {
        "head": head,
        "tracked_files": count,
        "source_inventory_sha256": fingerprint.hexdigest(),
    }


@dataclass(frozen=True)
class Step:
    name: str
    argv: tuple[str, ...]
    cwd: Path
    requires: tuple[str, ...] = ()
    allow_public_dependency_bootstrap: bool = False


def skipped_gate_steps(root: Path) -> frozenset[str]:
    """Steps the active hardening profile skips (production/hardening.toml); production skips none."""
    path = root / "production/hardening.toml"
    if os.environ.get("AIGP_FULL_TESTS") == "1" or not path.is_file():
        return frozenset()
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    return frozenset(config["profiles"][config["mode"]]["skip_gate_steps"])


def validation_plan(root: Path, output: Path, selection: dict | None = None) -> tuple[Step, ...]:
    """The full gate, or only the steps an affected-only `selection` chose (ci_impact.select)."""
    skipped = set(skipped_gate_steps(root))
    steps = _full_validation_plan(root, output)
    if selection is not None and selection["mode"] == "affected":
        steps = _affected_steps(steps, selection, output)
        skipped |= {step.name for step in _full_validation_plan(root, output)} - {
            step.name for step in steps
        }
    return tuple(
        Step(
            step.name,
            step.argv,
            step.cwd,
            tuple(name for name in step.requires if name not in skipped),
            step.allow_public_dependency_bootstrap,
        )
        for step in steps
        if step.name not in skipped
    )


def _affected_steps(full: tuple[Step, ...], selection: dict, output: Path) -> tuple[Step, ...]:
    chosen = selection["steps"]
    steps = []
    for step in full:
        if step.name == "lint" and "lint" in chosen:
            ruff = step.argv[: step.argv.index("check") + 1]
            # Only the changed files; no wait for the slow history secret scan.
            steps.append(
                Step(
                    step.name, (*ruff, *selection["lint_files"]), step.cwd, ("python-environment",)
                )
            )
        elif step.name in chosen:
            steps.append(step)
    if ci_impact.TEST_STEP in chosen:
        # Several pytest runs share the --jobs workers, like sdk-tests and api-and-architecture.
        chunks = ci_impact.test_chunks(full[0].cwd, selection["tests"], TEST_CHUNKS)
        for number, tests in enumerate(chunks, 1):
            name = f"{ci_impact.TEST_STEP}-{number}"
            steps.append(
                Step(
                    name,
                    ("uv", "run", "--no-sync", "pytest", *junit(output, name), "-q", *tests),
                    full[0].cwd,
                    ("lint", "python-environment"),
                    # Same exception as sdk-tests: the packaging proof warms its own resolver cache.
                    allow_public_dependency_bootstrap=any(
                        t.startswith("tests/packaging/") for t in tests
                    ),
                )
            )
    return tuple(steps)


def record_selection(
    selection: dict | None, plan: tuple[Step, ...], full: tuple[Step, ...]
) -> dict:
    """Evidence of what ran and, just as important, which full-gate steps did not."""
    if selection is None:
        return {"mode": "full", "reason": "default: no --changed-since"}
    planned = {step.name for step in plan}
    record = dict(selection)
    if selection["mode"] == "full":
        record["reason"] = "escalated to the full gate: " + "; ".join(selection["escalations"])
    record["not_run"] = [step.name for step in full if step.name not in planned]
    record["skipped_by_hardening_profile"] = sorted(
        name
        for name in selection["steps"]
        if name not in planned and not any(item.startswith(f"{name}-") for item in planned)
    )
    return record


def _full_validation_plan(root: Path, output: Path) -> tuple[Step, ...]:
    web = root / "apps/console/web"
    uv = ("uv", "run", "--no-sync")
    return (
        Step("lock", ("uv", "lock", "--check"), root),
        Step("secret-scan", (sys.executable, "scripts/check_secrets.py"), root),
        Step(
            "python-environment",
            ("uv", "sync", "--all-packages", "--all-extras", "--frozen", "--check"),
            root,
            ("lock",),
        ),
        Step("web-dependencies", ("npm", "ls", "--all"), web, ("lock",)),
        Step(
            "release-receipts",
            (*uv, "python", "-m", "agentic_harness_testing.publication", "receipts", "--check"),
            root,
            ("python-environment",),
        ),
        Step(
            "release",
            (*uv, "python", "tools/release.py", "check"),
            root,
            ("python-environment",),
        ),
        # F8.1, F8.5: a clean clone of HEAD syncs frozen with every extra and passes tests/packaging.
        Step(
            "fresh-clone",
            (*uv, "python", "tools/release.py", "fresh-clone", "--output", str(output / "fresh-clone")),
            root,
            ("python-environment",),
        ),
        Step(
            "lint",
            (
                *uv,
                "ruff",
                "check",
                "sdk",
                "blueprints",
                "tests",
                "apps",
                "tools/local_ci.py",
                "tools/check_cfn.py",
                "tools/release.py",
                "tools/ci_impact.py",
                "tools/cloud_identity.py",
                "tools/ci_trace.py",
                "scripts",
            ),
            root,
            ("release-receipts", "release", "web-dependencies", "secret-scan"),
        ),
        Step(
            "sdk-tests",
            (*uv, "pytest", *junit(output, "sdk-tests"), "-q"),
            root,
            ("lint",),
            allow_public_dependency_bootstrap=True,
        ),
        Step("check-cfn", (*uv, "python", "tools/check_cfn.py"), root, ("lint",)),
        Step(
            "api-and-architecture",
            (
                *uv,
                "pytest",
                *junit(output, "api-and-architecture"),
                "apps/console/api/tests",
                "tests/architecture",
                "-q",
            ),
            root,
            ("lint",),
        ),
        Step(
            "sdk-build",
            (
                "uv",
                "build",
                "--all-packages",
                "--no-sources",
                "--out-dir",
                str(output / "distributions"),
            ),
            root,
            ("sdk-tests", "api-and-architecture", "check-cfn"),
        ),
        Step(
            "detached-signature-verifier",
            ("go", "test", "-mod=readonly", "./..."),
            root / "blueprints/delivery/cd/tools/detached-signature-verifier",
            ("lint",),
        ),
        Step("web-build", ("npm", "run", "build"), web, ("lint",)),
        Step("web-units", ("npm", "test"), web, ("web-build",)),
        # One process owns both projects and their shared 8088/5274 servers.
        Step(
            "browser-desktop-and-narrow",
            ("npm", "run", "test:e2e", "--", "--project=desktop", "--project=narrow"),
            web,
            ("web-units", "api-and-architecture", "sdk-tests"),
        ),
    )


def preparation_plan(root: Path, output: Path) -> tuple[Step, ...]:
    web = root / "apps/console/web"
    return (
        Step("prepare-python", ("uv", "sync", "--all-packages", "--all-extras", "--frozen"), root),
        Step("prepare-web", ("npm", "ci"), web),
        Step(
            "prepare-browser",
            ("npm", "exec", "--no", "--", "playwright", "install", "chromium"),
            web,
        ),
        Step(
            "prepare-go",
            ("go", "mod", "download"),
            root / "blueprints/delivery/cd/tools/detached-signature-verifier",
        ),
        Step(
            "prepare-build-cache",
            (
                "uv",
                "build",
                "--all-packages",
                "--no-sources",
                "--out-dir",
                str(output / "setup-distributions"),
            ),
            root,
        ),
    )


def check_ports() -> None:
    for port in (8088, 5274):
        with socket.socket() as connection:
            connection.settimeout(0.3)
            if connection.connect_ex(("127.0.0.1", port)) == 0:
                raise ValueError(
                    f"Port {port} is in use. Finish the existing check; no process was stopped."
                )


def terminate(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "posix":
        os.killpg(process.pid, signal.SIGTERM)
    else:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait(timeout=5)


def dump_and_kill(process: subprocess.Popen, log: Path, grace: float) -> None:
    """Write the step's process tree and every Python thread stack to its log, then stop it."""
    with log.open("ab") as stream:
        stream.write(
            f"\n[local_ci] still running {grace:g}s after the pytest summary; process tree and "
            "thread stacks follow, then the step is killed and fails.\n".encode()
        )
        stream.flush()
        if os.name == "posix":
            pids = subprocess.run(
                ("pgrep", "-g", str(process.pid)), capture_output=True, text=True
            ).stdout.split()
            if pids:
                subprocess.run(
                    ("ps", "-o", "pid,ppid,etime,stat,command", "-p", ",".join(pids)),
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                )
    if os.name == "posix" and process.poll() is None:
        # PYTHONFAULTHANDLER=1 (validation_environment): each Python process dumps all threads.
        os.killpg(process.pid, signal.SIGABRT)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    terminate(process)


def slowest_tests(reports: list[Path], count: int = 10) -> list[dict]:
    """The slowest test cases in the JUnit `reports`, slowest first."""
    cases = [
        {
            "test": f"{case.get('file') or case.get('classname')}::{case.get('name')}",
            "seconds": round(float(case.get("time") or 0), 2),
        }
        for report in reports
        if report.is_file()
        for case in ElementTree.parse(report).iter("testcase")
    ]
    return sorted(cases, key=lambda case: -case["seconds"])[:count]


def skipped_tests(reports: list[Path]) -> dict:
    """Skipped test cases in the JUnit `reports`; kit skips (tests/onboarding_agent_kit.py) counted apart."""
    messages = [
        skipped.get("message") or ""
        for report in reports
        if report.is_file()
        for skipped in ElementTree.parse(report).iter("skipped")
    ]
    return {
        "skipped": len(messages),
        "kit_skipped": sum("onboarding-agent kit:" in message for message in messages),
    }


def timing(wall_start: float, active_start: float, wall_clock=time.time, active_clock=time.monotonic) -> dict:
    """Wall and active (monotonic) seconds; on macOS monotonic time stops while the host sleeps."""
    wall, active = wall_clock() - wall_start, active_clock() - active_start
    result = {"duration_seconds": round(wall, 2), "active_seconds": round(active, 2)}
    if wall - active > SUSPENDED_THRESHOLD_SECONDS:
        result["host_suspended_seconds"] = round(wall - active, 2)
    return result


def check_web_lock(web: Path) -> dict:
    """Require installed package versions to match the committed npm lock."""
    packages = json.loads((web / "package-lock.json").read_text())["packages"]
    verified, absent_optional = 0, 0
    namespace = (web / "node_modules").resolve()
    for name, entry in packages.items():
        if name == "":
            continue
        package = web / name / "package.json"
        if not name.startswith("node_modules/") or not package.resolve().is_relative_to(namespace):
            raise ValueError("Web dependency inventory contains an unsupported installation path.")
        if not package.is_file() and entry.get("optional"):
            absent_optional += 1
            continue
        if not package.is_file() or json.loads(package.read_text()).get("version") != entry.get(
            "version"
        ):
            raise ValueError(f"Installed dependency differs from package-lock.json: {name}")
        verified += 1
    return {"verified_packages": verified, "absent_optional_packages": absent_optional}


def run_step(
    step: Step,
    output: Path,
    environment: dict[str, str],
    timeout: int,
    cancelled: Event | None = None,
    exit_grace: float = EXIT_GRACE_SECONDS,
) -> dict:
    started = utc()
    wall_start, active_start = time.time(), time.monotonic()
    log = output / f"{step.name}.log"
    result = {
        "name": step.name,
        "argv": list(step.argv),
        "cwd": str(step.cwd),
        "public_dependency_bootstrap": step.allow_public_dependency_bootstrap,
        "started_at": started,
        "log": str(log),
        "status": "failed",
        "exit_code": None,
    }
    step_environment = dict(environment)
    if step.allow_public_dependency_bootstrap:
        # The packaging test warms a dedicated fresh resolver cache before its
        # explicit offline install proof. Cloud credential fences remain intact.
        step_environment["UV_OFFLINE"] = "0"
    try:
        log.write_bytes(b"")
        # Append mode: the watchdog's notes and the child's stack dumps never overwrite each other.
        with log.open("ab") as stream:
            process = subprocess.Popen(
                step.argv,
                cwd=step.cwd,
                env=step_environment,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",
            )
            deadline = time.monotonic() + timeout
            summary_seen = None
            while True:
                with log.open("rb") as tail:
                    tail.seek(max(0, log.stat().st_size - 4096))
                    last = (tail.read().rstrip().splitlines() or [b""])[-1]
                if not PYTEST_SUMMARY.match(last):
                    summary_seen = None  # only pytest's final line counts, not output before it
                elif summary_seen is None:
                    summary_seen = time.monotonic()
                elif time.monotonic() - summary_seen >= exit_grace and process.poll() is None:
                    dump_and_kill(process, log, exit_grace)
                    result["status"] = "hung_after_summary"
                    break
                if (cancelled and cancelled.is_set()) or time.monotonic() >= deadline:
                    terminate(process)
                    result["status"] = (
                        "cancelled" if cancelled and cancelled.is_set() else "timed_out"
                    )
                    break
                try:
                    result["exit_code"] = process.wait(
                        timeout=max(0.01, min(1, deadline - time.monotonic(), exit_grace))
                    )
                    result["status"] = "passed" if result["exit_code"] == 0 else "failed"
                    break
                except subprocess.TimeoutExpired:
                    continue
    except OSError as error:
        result["error"] = str(error)
    result["ended_at"] = utc()
    result.update(timing(wall_start, active_start))
    return result


def run_plan(
    steps: tuple[Step, ...],
    root: Path,
    output: Path,
    environment: dict[str, str],
    *,
    workers: int,
    timeout: int,
    baseline: dict,
) -> dict:
    names = {step.name for step in steps}
    if len(names) != len(steps) or any(set(step.requires) - names for step in steps):
        raise ValueError("Invalid validation dependency graph.")
    output.mkdir(parents=True, exist_ok=True)
    pending = list(steps)
    results: dict[str, dict] = {}
    running = {}
    source_errors = []
    cancelled = Event()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        try:
            while pending or running:
                try:
                    if git(root, "rev-parse", "HEAD").decode().strip() != baseline["head"] or git(
                        root, "status", "--porcelain"
                    ):
                        raise ValueError("Source changed while validation was running.")
                except (OSError, subprocess.SubprocessError, ValueError) as error:
                    if str(error) not in source_errors:
                        source_errors.append(str(error))
                    cancelled.set()
                for step in tuple(pending):
                    if source_errors or any(
                        results.get(name, {}).get("status")
                        in {"failed", "timed_out", "hung_after_summary", "cancelled", "skipped"}
                        for name in step.requires
                    ):
                        results[step.name] = {
                            "name": step.name,
                            "status": "skipped",
                            "reason": "Source changed or a prerequisite failed.",
                        }
                        pending.remove(step)
                    elif len(running) < workers and all(
                        results.get(name, {}).get("status") == "passed" for name in step.requires
                    ):
                        running[
                            executor.submit(run_step, step, output, environment, timeout, cancelled)
                        ] = step
                        pending.remove(step)
                if not running and pending:
                    raise ValueError("Validation dependency graph contains a cycle.")
                if running:
                    completed, _ = wait(running, timeout=1, return_when=FIRST_COMPLETED)
                    for future in completed:
                        step = running.pop(future)
                        results[step.name] = future.result()
                        print(f"{step.name}: {results[step.name]['status']}", flush=True)
        except KeyboardInterrupt:
            cancelled.set()
            source_errors.append("Validation interrupted; only its own processes were stopped.")
            for step in pending:
                results[step.name] = {
                    "name": step.name,
                    "status": "skipped",
                    "reason": "Validation interrupted.",
                }
            for future, step in running.items():
                results[step.name] = future.result()
    try:
        final = source_snapshot(root)
        if final != baseline:
            source_errors.append("Source inventory differs from the original clean commit.")
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        final = None
        source_errors.append(str(error))
    ordered = [results[step.name] for step in steps]
    return {
        "steps": ordered,
        "source_end": final,
        "source_errors": source_errors,
        "passed": not source_errors and all(result["status"] == "passed" for result in ordered),
    }


def keep_report(root: Path, report_file: Path, head: str | None) -> Path:
    """F9.3: keep every gate report under build/gate/<UTC>-<sha>/ so a PR can link it."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    kept = root / "build/gate" / f"{stamp}-{(head or 'unknown')[:12]}"
    kept.mkdir(parents=True, exist_ok=False)
    return Path(shutil.copy2(report_file, kept / "report.json"))


def validation_environment(output: Path, *, offline: bool) -> dict[str, str]:
    environment = dict(os.environ)
    empty = output / "empty-cloud-config"
    empty.write_text("")
    cloud_identity.seal(environment, str(empty))
    environment.update(
        {
            "AIGP_TEST_TIMEOUT_SECONDS": str(TEST_TIMEOUT_SECONDS),
            "PYTHONFAULTHANDLER": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "GOTOOLCHAIN": "local",
            "AIGP_CONSOLE_AUDIT_DIR": str(output / "browser"),
        }
    )
    if offline:
        environment.update({"UV_OFFLINE": "1", "GOPROXY": "off"})
    else:
        environment.pop("UV_OFFLINE", None)
        environment.pop("GOPROXY", None)
    return environment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--output",
        type=Path,
        help="New evidence directory outside source or beneath ignored build/.",
    )
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=3)
    parser.add_argument("--step-timeout", type=int, default=1800)
    parser.add_argument(
        "--prepare-dependencies",
        action="store_true",
        help="Explicitly install frozen dependencies and warm caches before checks.",
    )
    parser.add_argument(
        "--changed-since",
        metavar="REF",
        help="Affected-only mode: run only the checks the change since merge-base(REF, HEAD) can "
        "affect (tools/ci-impact.toml). Default: the full gate.",
    )
    parser.add_argument(
        "--plan", action="store_true", help="Print commands only; this is not a validation result."
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = (
        args.output or root / "build/local-ci" / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    ).resolve()
    if args.step_timeout < 1:
        parser.error("--step-timeout must be positive")
    if output.is_relative_to(root) and not output.is_relative_to(root / "build"):
        parser.error("Evidence must be outside source or under ignored build/.")
    if args.plan:
        selection = ci_impact.select(root, args.changed_since) if args.changed_since else None
        plan = validation_plan(root, output, selection)
        steps = [
            {
                "name": step.name,
                "argv": step.argv,
                "cwd": str(step.cwd),
                "requires": step.requires,
                "public_dependency_bootstrap": step.allow_public_dependency_bootstrap,
            }
            for step in plan
        ]
        if selection is not None:
            steps = {
                "selection": record_selection(selection, plan, validation_plan(root, output)),
                "steps": steps,
            }
        print(json.dumps(steps, indent=2))
        return 0
    if output.exists():
        parser.error("Use a new evidence directory; existing results are never overwritten.")
    output.mkdir(parents=True)
    report = {
        "schema_version": "aigp.local-validation.v1",
        "evidence_kind": "local_controlled_checks",
        "started_at": utc(),
        "root": str(root),
        "output": str(output),
        "passed": False,
        "dependency_preparation_requested": args.prepare_dependencies,
        "steps": [],
    }
    wall_start, active_start = time.time(), time.monotonic()
    lock = root / "build/local-ci/active-run"
    acquired = False
    try:
        baseline = source_snapshot(root)
        report["source_start"] = baseline
        check_ports()
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.mkdir()  # Serialize every invocation, regardless of evidence location.
        acquired = True
        if sys.platform == "darwin" and shutil.which("caffeinate"):
            # Stops idle sleep for this run; a closed lid on battery still sleeps (see report).
            subprocess.Popen(("caffeinate", "-i", "-w", str(os.getpid())))
        (lock / "owner.json").write_text(
            json.dumps(
                {"pid": os.getpid(), "output": str(output), "started_at": report["started_at"]}
            )
        )
        missing = [
            name for name in ("uv", "npm", "node", "go", "gitleaks", "cfn-guard")
            if not shutil.which(name)
        ]
        if missing:
            raise ValueError(f"Install required tools explicitly first: {', '.join(missing)}")
        if not args.prepare_dependencies and (
            not (root / ".venv").is_dir()
            or not (root / "apps/console/web/node_modules/.bin/playwright").is_file()
        ):
            raise ValueError(
                "Prepared Python and web dependencies are required. Use --prepare-dependencies explicitly when no other checks are running."
            )
        report["tool_versions"] = {
            name: subprocess.check_output(
                (name, "version" if name == "go" else "--version"), text=True
            ).strip()
            for name in ("uv", "npm", "node", "go", "gitleaks", "cfn-guard")
        }
        if args.prepare_dependencies:
            report["preparation"] = []
            for step in preparation_plan(root, output):
                result = run_step(
                    step, output, validation_environment(output, offline=False), args.step_timeout
                )
                report["preparation"].append(result)
                if result["status"] != "passed":
                    raise ValueError("Explicit dependency preparation failed; checks did not run.")
            if source_snapshot(root) != baseline:
                raise ValueError("Source changed during dependency preparation.")
        report["web_lock_inventory"] = check_web_lock(root / "apps/console/web")
        selection = ci_impact.select(root, args.changed_since) if args.changed_since else None
        plan = validation_plan(root, output, selection)
        report["selection"] = record_selection(selection, plan, validation_plan(root, output))
        report["mode"] = report["selection"]["mode"]
        report.update(
            run_plan(
                plan,
                root,
                output,
                validation_environment(output, offline=True),
                workers=args.jobs,
                timeout=args.step_timeout,
                baseline=baseline,
            )
        )
        report["slowest_tests"] = slowest_tests(sorted(output.glob("*.junit.xml")))
        report.update(skipped_tests(sorted(output.glob("*.junit.xml"))))
        if report["passed"]:
            # Commit this file as tools/ci-test-durations.json to rebalance future chunks.
            durations = output / "ci-test-durations.json"
            refreshed = ci_impact.refresh_durations(root, sorted(output.glob("*.junit.xml")))
            durations.write_text(json.dumps(refreshed, indent=2) + "\n")
            # The next gate on this machine balances its chunks with these (ci_impact.test_chunks).
            cache = root / ci_impact.DURATIONS_CACHE
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(durations.read_text())
            report["test_durations"] = str(durations)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        report["error"] = str(error)
    finally:
        if "source_start" in report:
            try:
                report["source_end"] = source_snapshot(root)
                if report["source_end"] != report["source_start"]:
                    report["passed"] = False
                    report["error"] = "Source changed before the validation report was finalized."
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                report["source_end"] = None
                report["passed"] = False
                report["error"] = str(error)
        report["ended_at"] = utc()
        report.update(timing(wall_start, active_start))
        if "host_suspended_seconds" in report:
            print(
                f"warning: the host slept for {report['host_suspended_seconds']:.0f}s during this "
                "gate; wall time is not test time (compare active_seconds).",
                flush=True,
            )
        (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        if acquired:
            (lock / "owner.json").unlink()
            lock.rmdir()
    kept = keep_report(root, output / "report.json", (report.get("source_start") or {}).get("head"))
    print(
        json.dumps(
            {
                "passed": report["passed"],
                # A gate whose kit tests skipped is green without them (tests/onboarding_agent_kit.py).
                "skipped": report.get("skipped"),
                "kit_skipped": report.get("kit_skipped"),
                "report": str(output / "report.json"),
                "kept": str(kept),
            }
        )
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
