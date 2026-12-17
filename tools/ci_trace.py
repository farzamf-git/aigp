#!/usr/bin/env python3
"""Build the test trace map that narrows the affected-only gate (tools/ci_impact.py).

`build` runs every test file the full gate runs in its own pytest process, so no file inherits
another's caches, and records what each one reached in this repository: every function it
started (by file and qualified name, `<module>` for an import), every file it opened, and
whether it started another process. The map is written to build/ci-impact-map.json.gz for the
clean HEAD it was built at; a file that fails is left out, so it is always selected.

Standard library only, like tools/local_ci.py.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
TOOL_ID = 4  # sys.monitoring ids 0-5 are free for tools; coverage.py uses 1
# Audit events that start another process: its code and reads are not traced.
SPAWN_EVENTS = frozenset(
    {"subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.fork", "os.forkpty", "os.spawn"}
)
STDLIB = os.path.dirname(os.__file__)
# pytest finding and importing test files: not a dependency of the test's result.
RUNNER = (f"{os.sep}_pytest{os.sep}", f"{os.sep}pluggy{os.sep}")
EXTRA_TEST_ROOTS = ("apps/console/api/tests", "tests/architecture")  # the full gate's other runs


def record(output: Path, pytest_args: list[str]) -> int:
    """Run pytest in this process and write what it reached in the repository to `output`.

    Keys: `path::qualname` for a started function (`<module>` for an import), `path` for a file
    opened, `path?` for one checked with os.stat/os.lstat (also when missing), `dir/` for a
    directory listed.
    """
    # Script runs put tools/ first on sys.path; plain pytest runs, like the gate's, do not.
    sys.path[:] = [entry for entry in sys.path if Path(entry or ".").resolve() != TOOLS]
    monitoring = sys.monitoring
    started: set[tuple[str, str]] = set()
    opened: set[str] = set()
    checked: set[str] = set()
    listed: set[str] = set()
    spawned: list[str] = []
    active = [True]

    def on_start(code, offset):
        started.add((code.co_filename, code.co_qualname))
        return monitoring.DISABLE  # once per code object is enough

    def is_path(value) -> bool:
        return isinstance(value, (str, bytes, os.PathLike))

    def by_runner(frame) -> bool:
        """Whether the first caller outside the standard library is pytest itself."""
        while frame and frame.f_code.co_filename.startswith(("<frozen", STDLIB)):
            frame = frame.f_back
        return bool(frame) and any(part in frame.f_code.co_filename for part in RUNNER)

    def on_audit(event, args):
        if not active[0]:
            return
        if event == "open" and is_path(args[0]):
            caller = sys._getframe(1)
            # The import system reading a module's source: the module's `<module>` start covers it.
            if caller.f_code.co_filename.startswith("<frozen importlib"):
                return
            # A traceback printing source lines (a logged exception) is not a read the test uses.
            while caller and Path(caller.f_code.co_filename).name in ("tokenize.py", "linecache.py"):
                caller = caller.f_back
            if caller and caller is not sys._getframe(1) and caller.f_code.co_filename.endswith(
                f"{os.sep}traceback.py"
            ):
                return
            opened.add(os.path.abspath(os.fsdecode(args[0])))
        elif event in ("os.listdir", "os.scandir"):  # also the import system's directory caches
            target = args[0]
            if (target is None or is_path(target)) and not by_runner(sys._getframe(1)):
                listed.add(os.path.abspath(os.fsdecode(target or ".")))
        elif event in SPAWN_EVENTS:
            spawned.append(event)

    real_stat, real_lstat = os.stat, os.lstat

    # Existence and type checks (Path.exists, os.path.isfile) have no audit event.
    def call(function, path, *args, **kwargs):
        if active[0] and is_path(path) and kwargs.get("dir_fd") is None:
            if not by_runner(sys._getframe(2)):  # past the os.stat/os.lstat lambda
                checked.add(os.path.abspath(os.fsdecode(path)))
        return function(path, *args, **kwargs)

    os.stat = lambda path, *args, **kwargs: call(real_stat, path, *args, **kwargs)
    os.lstat = lambda path, *args, **kwargs: call(real_lstat, path, *args, **kwargs)
    monitoring.use_tool_id(TOOL_ID, "aigp-ci-trace")
    monitoring.register_callback(TOOL_ID, monitoring.events.PY_START, on_start)
    monitoring.set_events(TOOL_ID, monitoring.events.PY_START)
    sys.addaudithook(on_audit)
    import pytest

    try:
        exit_code = int(pytest.main(pytest_args))
    finally:
        monitoring.set_events(TOOL_ID, 0)
        active[0] = False
    root = os.path.realpath(os.getcwd())  # build runs each file from the repository root

    def inside(name: str) -> str | None:
        path = os.path.realpath(name)
        if path == root:
            return ""
        return path[len(root) + 1 :] if path.startswith(root + os.sep) else None

    files = {name: inside(name) for name in {f for f, _ in started} | opened | checked | listed}
    reached = sorted(
        {f"{files[name]}::{qualname}" for name, qualname in started if files[name] is not None}
        | {files[name] for name in opened if files[name]}
        | {f"{files[name]}?" for name in checked if files[name]}
        | {f"{files[name]}/" for name in listed if files[name] is not None}
    )
    output.write_text(json.dumps({"exit": exit_code, "reached": reached, "spawned": bool(spawned)}))
    return exit_code


def gate_test_files(root: Path) -> list[str]:
    """Every test file the full gate's pytest runs collect."""
    import ci_impact

    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    roots = (*config["tool"]["pytest"]["ini_options"]["testpaths"], *EXTRA_TEST_ROOTS)
    return sorted(
        path
        for path in ci_impact._git(root, "ls-files")
        if path.startswith(tuple(f"{entry}/" for entry in roots))
        and path.endswith(".py")
        and Path(path).name.startswith("test_")
    )


def _ignored(root: Path, paths: set[str]) -> set[str]:
    """The paths Git ignores (the virtual environment, caches, build output): never a change."""
    candidates = sorted(path for path in paths if path)
    run = subprocess.run(
        ("git", "check-ignore", "--stdin", "-z"),
        cwd=root,
        input="\0".join(candidates).encode(),
        capture_output=True,
    )
    if run.returncode not in (0, 1):  # 1: none ignored
        raise SystemExit(f"git check-ignore failed: {run.stderr.decode()}")
    return {item.decode() for item in run.stdout.split(b"\0") if item}


def _head(root: Path) -> str:
    return subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=root, text=True).strip()


def build(root: Path, jobs: int) -> dict:
    import ci_impact
    import local_ci  # the gate's controlled environment: no cloud identity, fake keys, timeouts

    head = _head(root)
    if ci_impact._git(root, "status", "--porcelain"):
        raise SystemExit("ci_trace build: the tree is not clean; the map must describe one commit")
    files = gate_test_files(root)
    with tempfile.TemporaryDirectory(prefix="aigp-ci-trace-") as scratch:
        work = Path(scratch)
        environment = local_ci.validation_environment(work, offline=True)

        def run(index_path: tuple[int, str]) -> tuple[str, dict | None, Path]:
            index, path = index_path
            out, report = work / f"{index}.json", work / f"{index}.junit.xml"
            args = ["-q", "-p", "no:cacheprovider", *local_ci.junit(work, str(index)), path]
            try:
                subprocess.run(
                    (sys.executable, str(Path(__file__).resolve()), "record", str(out), "--", *args),
                    cwd=root,
                    env=environment,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=local_ci.TEST_TIMEOUT_SECONDS * 2,
                )
                data = json.loads(out.read_text())
            except (OSError, subprocess.SubprocessError, ValueError):
                return path, None, report
            # 0: passed; 5: nothing collected (every test skipped by the hardening profile).
            return path, data if data["exit"] in (0, 5) else None, report

        started = time.monotonic()
        with ThreadPoolExecutor(jobs) as pool:
            results = list(pool.map(run, enumerate(files)))
        ignored = _ignored(root, {key.partition("::")[0].rstrip("/?") for _, data, _ in results
                                  if data for key in data["reached"]})
        keys: dict[str, int] = {}
        tests = {}
        for path, data, _ in results:
            if data is not None:
                reached = [k for k in data["reached"] if k.partition("::")[0].rstrip("/?") not in ignored]
                tests[path] = {
                    "reached": [keys.setdefault(key, len(keys)) for key in reached],
                    "spawned": data["spawned"],
                }
        reports = [report for _, _, report in results if report.is_file()]
        durations = ci_impact.refresh_durations(root, reports)
        if _head(root) != head or ci_impact._git(
            root, "status", "--porcelain"
        ):
            raise SystemExit("ci_trace build: the tree changed while tracing; no map written")
    trace = {
        "schema_version": ci_impact.TRACE_SCHEMA,
        "commit": head,
        "keys": sorted(keys, key=keys.__getitem__),
        "tests": tests,
    }
    target = root / ci_impact.TRACE_MAP
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")  # tools/land.sh copies it while a build runs
    with gzip.open(partial, "wt", encoding="utf-8") as stream:
        json.dump(trace, stream)
    partial.replace(target)
    (root / ci_impact.DURATIONS_CACHE).write_text(json.dumps(durations, indent=2) + "\n")
    return {
        "commit": head,
        "map": str(target),
        "traced": len(tests),
        "left_out": sorted(path for path, data, _ in results if data is None),
        "seconds": round(time.monotonic() - started, 1),
    }


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["record"]:
        if len(argv) < 3 or argv[2] != "--":
            raise SystemExit("usage: ci_trace.py record OUT.json -- <pytest args>")
        return record(Path(argv[1]), argv[3:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build",))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args(argv)
    sys.path.insert(0, str(TOOLS))
    print(json.dumps(build(args.root.resolve(), args.jobs), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
