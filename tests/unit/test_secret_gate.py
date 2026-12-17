"""The local scanner must fail visibly and never print matched credential values."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

SPEC = importlib.util.spec_from_file_location(
    "aigp_secret_gate", Path(__file__).resolve().parents[2] / "scripts/check_secrets.py"
)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


@pytest.mark.parametrize("exit_code,body", [(2, "scanner error"), (0, "{}"), (1, "[]"), (0, "")])
def test_unavailable_or_inconsistent_scanner_is_not_a_pass(monkeypatch, tmp_path, exit_code, body):
    monkeypatch.setattr(
        gate.subprocess, "run",
        Mock(return_value=subprocess.CompletedProcess([], exit_code, stdout=body, stderr="")),
    )
    with pytest.raises(RuntimeError):
        gate.run_scan("scanner", tmp_path / "config", tmp_path, False)


def test_inline_and_ignore_file_bypasses_do_not_affect_history_scan(monkeypatch, tmp_path):
    def scanner(args, **kwargs):
        ignore = Path(args[args.index("--gitleaks-ignore-path") + 1])
        assert not ignore.is_relative_to(tmp_path)
        assert ignore.read_bytes() == b""
        return subprocess.CompletedProcess([], 0, stdout="[]", stderr="")

    runner = Mock(side_effect=scanner)
    monkeypatch.setattr(gate.subprocess, "run", runner)
    gate.run_scan("scanner", tmp_path / "config", tmp_path, True)
    args = runner.call_args.args[0]
    assert "--ignore-gitleaks-allow" in args
    assert "--log-opts=--all --full-history" in args
    assert "--redact=100" in args


def test_external_symlink_is_scanned_as_a_reference_without_reading_its_target(
    monkeypatch, tmp_path
):
    root, snapshot = tmp_path / "repo", tmp_path / "snapshot"
    root.mkdir()
    snapshot.mkdir()
    outside = tmp_path / "private"
    outside.write_text("must never enter the snapshot")
    (root / "link").symlink_to(outside)
    monkeypatch.setattr(
        gate.subprocess, "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, stdout=b"link\0", stderr=b"")),
    )
    gate.repository_files(root, snapshot)
    assert not (snapshot / "link").is_symlink()
    assert (snapshot / "link").read_text() == str(outside)


def test_dangling_symlink_target_is_still_scanned(monkeypatch, tmp_path):
    root, snapshot = tmp_path / "repo", tmp_path / "snapshot"
    root.mkdir()
    snapshot.mkdir()
    (root / "link").symlink_to("missing-target")
    monkeypatch.setattr(
        gate.subprocess, "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, stdout=b"link\0", stderr=b"")),
    )
    gate.repository_files(root, snapshot)
    assert (snapshot / "link").read_text() == "missing-target"


def test_symlink_ancestor_cannot_import_private_external_files(monkeypatch, tmp_path):
    root, snapshot, outside = tmp_path / "repo", tmp_path / "snapshot", tmp_path / "private"
    for path in (root, snapshot, outside):
        path.mkdir()
    (outside / "item").write_text("must not be read")
    (root / "nested").symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr(
        gate.subprocess, "run",
        Mock(return_value=subprocess.CompletedProcess([], 0, stdout=b"nested/item\0", stderr=b"")),
    )
    with pytest.raises(RuntimeError, match="symlink ancestor"):
        gate.repository_files(root, snapshot)
    assert not (snapshot / "nested" / "item").exists()


def test_scanner_findings_print_locations_without_matched_values(monkeypatch, tmp_path, capsys):
    (tmp_path / ".gitleaks.toml").write_text("configuration")
    monkeypatch.setattr(gate.shutil, "which", lambda _: "scanner")
    monkeypatch.setattr(gate, "repository_files", lambda *_: None)
    sensitive = "value-must-not-appear-in-output"
    finding = {
        "RuleID": "fixture-rule",
        "File": "fixture.txt",
        "StartLine": 2,
        "Secret": sensitive,
        "Match": sensitive,
    }
    monkeypatch.setattr(gate, "run_scan", lambda *_: (1, [finding]))
    monkeypatch.setattr("sys.argv", ["check_secrets.py", "--repo", str(tmp_path)])
    assert gate.main() == 1
    output = capsys.readouterr().out
    assert "fixture-rule: fixture.txt:2" in output
    assert sensitive not in output
    assert json.dumps(finding) not in output
