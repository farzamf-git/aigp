"""Diff-scoped formatting controls for pull-request CI profiles."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path


def _git_paths(repository: Path, *arguments: str) -> tuple[Path, ...]:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=repository,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        message = completed.stderr.decode(errors="replace").strip()
        raise RuntimeError(message or "git path discovery failed")
    return tuple(Path(value.decode()) for value in completed.stdout.split(b"\0") if value)


def changed_python_paths(
    repository: Path,
    *,
    baseline_ref: str,
    targets: tuple[str, ...],
) -> tuple[Path, ...]:
    """Return changed and untracked Python files under adopted targets."""

    changed = _git_paths(
        repository,
        "diff",
        "--name-only",
        "-z",
        baseline_ref,
        "--",
        *targets,
    )
    untracked = _git_paths(
        repository,
        "ls-files",
        "--others",
        "--exclude-standard",
        "-z",
        "--",
        *targets,
    )
    return tuple(
        sorted(
            {
                path
                for path in (*changed, *untracked)
                if path.suffix == ".py" and (repository / path).is_file()
            },
            key=lambda path: path.as_posix(),
        )
    )


def main() -> int:
    """Run Ruff formatting over only changed Python files."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ref", required=True)
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--target", action="append", dest="targets", default=[])
    args = parser.parse_args()
    repository = args.repository.resolve()
    targets = tuple(args.targets) or (".",)
    paths = changed_python_paths(
        repository,
        baseline_ref=args.baseline_ref,
        targets=targets,
    )
    if not paths:
        print("No changed Python files require formatting.")
        return 0
    completed = subprocess.run(
        ["ruff", "format", "--check", *(path.as_posix() for path in paths)],
        cwd=repository,
        check=False,
    )
    return completed.returncode


__all__ = ["changed_python_paths", "main"]
