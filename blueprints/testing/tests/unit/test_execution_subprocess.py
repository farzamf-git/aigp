"""Tests for shell-free local subprocess execution."""

import subprocess
from pathlib import Path

import pytest

from agentic_harness_testing.execution import (
    CommandSpec,
    ExecutionDeniedError,
    ExecutionPolicy,
    LocalSubprocessRunner,
    MutationGuard,
)


def test_subprocess_uses_registered_argv_without_shell_parsing() -> None:
    captured: dict[str, object] = {}

    def invoke(argv, *, cwd, env, timeout):
        captured.update(argv=tuple(argv), cwd=cwd, env=env, timeout=timeout)
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    runner = LocalSubprocessRunner(
        MutationGuard(
            ExecutionPolicy(
                allowed_commands=frozenset({"python"}),
                max_subprocess_seconds=10,
            )
        ),
        invoker=invoke,
    )
    spec = CommandSpec(
        argv=("python", "-c", "print('a; still one argument')"),
        cwd=Path("/tmp"),
        environment={"CERTIFICATION": "local"},
        timeout_seconds=5,
        inherit_environment=False,
    )

    outcome = runner.run(spec)

    assert outcome.succeeded
    assert captured["argv"] == spec.argv
    assert captured["env"] == {"CERTIFICATION": "local"}
    assert captured["timeout"] == 5


def test_subprocess_rejects_unregistered_command_and_excessive_timeout() -> None:
    guard = MutationGuard(
        ExecutionPolicy(
            allowed_commands=frozenset({"python"}),
            max_subprocess_seconds=5,
        )
    )
    runner = LocalSubprocessRunner(guard)

    with pytest.raises(ExecutionDeniedError, match="not allowed"):
        runner.run(CommandSpec(argv=("bash", "-c", "true")))
    with pytest.raises(ExecutionDeniedError, match="timeout"):
        runner.run(CommandSpec(argv=("python", "--version"), timeout_seconds=6))


def test_subprocess_output_is_bounded() -> None:
    def invoke(argv, *, cwd, env, timeout):
        return subprocess.CompletedProcess(argv, 1, stdout="123456", stderr="abcdef")

    runner = LocalSubprocessRunner(
        MutationGuard(ExecutionPolicy(allowed_commands=frozenset({"probe"}))),
        invoker=invoke,
        output_limit=3,
    )

    outcome = runner.run(CommandSpec(argv=("probe",), inherit_environment=False))

    assert outcome.stdout == "456"
    assert outcome.stderr == "def"
