#!/usr/bin/env python3
"""Scan repository files and reachable Git history without a hosted CI service."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def run_scan(binary: str, config: Path, source: Path, history: bool) -> tuple[int, list]:
    command = [
        binary,
        "git" if history else "dir",
        "--config",
        str(config),
        "--redact=100",
        "--ignore-gitleaks-allow",
        "--max-decode-depth=5",
        "--max-archive-depth=2",
        "--no-banner",
        "--no-color",
        "--report-format=json",
        "--report-path=-",
    ]
    if history:
        command.append("--log-opts=--all --full-history")
    # Keep ignore input outside the scanned checkout. A repository file with
    # this name must never become an unreviewed bypass of the release gate.
    with tempfile.TemporaryDirectory(prefix="aigp-empty-scanner-ignore-") as directory:
        ignore = Path(directory) / ".gitleaksignore"
        ignore.write_text("")
        result = subprocess.run(
            [*command, "--gitleaks-ignore-path", str(ignore), str(source)],
            capture_output=True, text=True, check=False,
        )
    if result.returncode not in (0, 1):
        # Do not echo scanner diagnostics: even error output can contain inputs.
        raise RuntimeError(f"Secret scanner failed with exit code {result.returncode}")
    try:
        findings = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("Secret scanner did not return a JSON report") from error
    if not isinstance(findings, list) or (result.returncode == 1 and not findings):
        raise RuntimeError("Secret scanner returned an inconsistent result")
    return result.returncode, findings


def repository_files(root: Path, destination: Path) -> None:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        check=True,
    )
    for raw in set(result.stdout.split(b"\0")) - {b""}:
        relative = Path(os.fsdecode(raw))
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError("Git returned an unsafe repository path")
        for parent in relative.parents:
            if parent != Path(".") and (root / parent).is_symlink():
                raise RuntimeError(f"Repository path has a symlink ancestor: {relative}")
        source = root / relative
        if source.is_symlink():
            # Do not follow a symlink outside the checkout. Its target string is
            # itself source content and must be scanned.
            content = os.fsencode(os.readlink(source))
        elif not source.exists():
            continue  # A tracked deletion is absent from the current worktree.
        elif source.is_file():
            content = source.read_bytes()
        else:
            raise RuntimeError(f"Unsupported repository entry: {relative}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--gitleaks", default="gitleaks", help="Installed Gitleaks executable")
    parser.add_argument("--current-only", action="store_true", help="Skip Git history")
    args = parser.parse_args()
    binary = shutil.which(args.gitleaks)
    if binary is None:
        parser.error("Install Gitleaks 8.30.1 or newer, or pass --gitleaks with its executable")
    root = args.repo.resolve()
    config = root / ".gitleaks.toml"
    if not config.is_file():
        parser.error("The selected repository needs its reviewed .gitleaks.toml")
    try:
        with tempfile.TemporaryDirectory(prefix="aigp-secret-check-") as directory:
            snapshot = Path(directory)
            repository_files(root, snapshot)
            scans = [("current", *run_scan(binary, config, snapshot, False))]
            if not args.current_only:
                scans.append(("history", *run_scan(binary, config, root, True)))
            failed = False
            for name, exit_code, findings in scans:
                print(f"{name}: {len(findings)} unreviewed findings")
                for finding in findings:
                    # Print locations, never matched text or credential values.
                    print(
                        f"  {finding.get('RuleID', 'unknown rule')}: "
                        f"{finding.get('File', 'unknown file')}:{finding.get('StartLine', '?')}"
                    )
                failed |= exit_code != 0 or bool(findings)
            return int(failed)
    except (OSError, subprocess.CalledProcessError, RuntimeError) as error:
        print(f"Secret check could not complete: {error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
