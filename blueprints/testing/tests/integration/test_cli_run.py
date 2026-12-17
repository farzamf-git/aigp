"""Executable local AIGP certification coverage."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from agentic_harness_testing.cli import main
from agentic_harness_testing.contracts import ProbeStatus
from agentic_harness_testing.evidence import LocalEvidenceStore
from agentic_harness_testing.execution import (
    CommandOutcome,
    ExecutionPolicy,
    LocalSubprocessRunner,
    MutationGuard,
)
from agentic_harness_testing.integrations import (
    build_harness_local_callables,
    build_harness_local_commands,
    load_harness_catalog,
)
from agentic_harness_testing.source import SourceIdentity

_REPOSITORY_ROOT = Path(__file__).resolve().parents[4]


class _RecordingRunner(LocalSubprocessRunner):
    def __init__(self) -> None:
        super().__init__(MutationGuard(ExecutionPolicy(allowed_commands=frozenset({"uv"}))))
        self.commands: list[tuple[str, ...]] = []

    def run(self, spec):  # type: ignore[no-untyped-def]
        self.commands.append(spec.argv)
        return CommandOutcome(
            argv=spec.argv,
            return_code=0,
            stdout="1 passed",
            stderr="",
        )


def test_local_command_registry_covers_every_manifest_reference() -> None:
    catalog = load_harness_catalog(_REPOSITORY_ROOT)

    commands = build_harness_local_commands(_REPOSITORY_ROOT, catalog)

    expected = {probe.runner_ref for manifest in catalog.manifests for probe in manifest.probes}
    assert set(commands) == expected
    assert all(command.argv[0] == "uv" for command in commands.values())
    assert all(command.cwd == _REPOSITORY_ROOT.resolve() for command in commands.values())
    assert all("pytest" in command.argv for command in commands.values())


def test_local_command_registry_loads_source_adapters_without_importable_harness() -> None:
    catalog = load_harness_catalog(_REPOSITORY_ROOT)
    real_import = __import__("importlib").import_module

    def import_without_harness(name: str):
        if name.startswith("blueprints."):
            raise ModuleNotFoundError(
                f"No module named {name!r}",
                name="blueprints",
            )
        return real_import(name)

    with patch(
        "agentic_harness_testing.integrations.local.importlib.import_module",
        side_effect=import_without_harness,
    ):
        commands = build_harness_local_commands(_REPOSITORY_ROOT, catalog)

    assert commands
    assert all(command.argv[0] == "uv" for command in commands.values())


def test_local_callables_memoize_identical_capability_commands(
    tmp_path: Path,
) -> None:
    catalog = load_harness_catalog(_REPOSITORY_ROOT)
    commands = build_harness_local_commands(_REPOSITORY_ROOT, catalog)
    runner = _RecordingRunner()
    manifest = next(item for item in catalog.manifests if item.capability == "contracts")
    first, second = manifest.probes[:2]
    shared_command = commands[first.runner_ref]
    callables = build_harness_local_callables(
        {
            "first-phase": shared_command,
            "second-phase": shared_command,
        },
        runner,
        LocalEvidenceStore(tmp_path / "evidence"),
    )
    context = _context(tmp_path)

    first_result = callables["first-phase"](first, context)
    second_result = callables["second-phase"](second, context)

    assert first_result.status is ProbeStatus.PASS
    assert second_result.status is ProbeStatus.PASS
    assert len(runner.commands) == 1
    assert second_result.summary.endswith("(reused capability result)")


def test_cli_run_writes_resumable_reports_for_one_capability(
    tmp_path: Path,
    monkeypatch,
) -> None:
    def invoke(
        argv: list[str],
        *,
        cwd: Path | None,
        env: dict[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, timeout
        return subprocess.CompletedProcess(argv, 0, "tests passed", "")

    monkeypatch.setattr(
        "agentic_harness_testing.cli.LocalSubprocessRunner",
        lambda guard: LocalSubprocessRunner(guard, invoker=invoke),
    )
    # Real Git on the whole checkout can exceed the resolver's 5 s probe under gate load;
    # resolution itself is tested in unit/test_source_identity.py.
    resolved: list[Path] = []

    def fixed_source_identity(repository_root: Path) -> SourceIdentity:
        resolved.append(repository_root)
        return SourceIdentity(revision="c" * 40, worktree_clean=True)

    monkeypatch.setattr(
        "agentic_harness_testing.cli.resolve_source_identity",
        fixed_source_identity,
    )

    result = main(
        [
            "run",
            "--repository-root",
            str(_REPOSITORY_ROOT),
            "--profile",
            "local",
            "--capability",
            "contracts",
            "--artifact-root",
            str(tmp_path),
            "--run-id",
            "test-local-run",
        ]
    )

    run_root = tmp_path / "test-local-run"
    summary = json.loads((run_root / "summary.json").read_text(encoding="utf-8"))
    assert result == 0
    assert summary["status"] == "PASS"
    assert summary["passed"] == 3
    assert (run_root / "plan.json").is_file()
    source = json.loads((run_root / "source.json").read_text(encoding="utf-8"))
    assert source["source_revision"] == "c" * 40
    assert source["worktree_clean"] is True
    assert resolved == [_REPOSITORY_ROOT.resolve()]
    assert source["plan_digest"]
    assert (run_root / "summary.md").is_file()
    assert (run_root / "results.xml").is_file()
    assert (run_root / "resume" / "test-local-run.json").is_file()


def _context(tmp_path: Path):
    from agentic_harness_testing.contracts import ExecutionContext

    return ExecutionContext(
        run_id="test-run",
        plan_digest="a" * 64,
        artifact_root=str(tmp_path),
    )
