"""Shell-free, bounded local subprocess primitives."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from agentic_harness_testing.execution.policy import ExecutionDeniedError, MutationGuard


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """A pre-registered command invocation.

    ``argv`` is always passed directly to the operating system. Shell parsing,
    interpolation, redirection, and command chaining are intentionally absent.
    """

    argv: tuple[str, ...]
    cwd: Path | None = None
    environment: Mapping[str, str] = field(default_factory=dict)
    timeout_seconds: int = 60
    inherit_environment: bool = False

    def __post_init__(self) -> None:
        if not self.argv or not self.argv[0].strip():
            raise ValueError("argv must contain an executable")
        if any("\x00" in value for value in self.argv):
            raise ValueError("argv cannot contain null bytes")
        if self.timeout_seconds < 1:
            raise ValueError("timeout_seconds must be positive")
        if any(not key or "\x00" in key or "=" in key for key in self.environment):
            raise ValueError("environment keys must be non-empty variable names")


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """Bounded subprocess result."""

    argv: tuple[str, ...]
    return_code: int
    stdout: str
    stderr: str

    @property
    def succeeded(self) -> bool:
        return self.return_code == 0


class ProcessInvoker(Protocol):
    """Injected operating-system process boundary."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None,
        env: Mapping[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]: ...


def _default_invoker(
    argv: Sequence[str],
    *,
    cwd: Path | None,
    env: Mapping[str, str],
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - argv is registered and shell=False
        argv,
        cwd=cwd,
        env=dict(env),
        timeout=timeout,
        check=False,
        capture_output=True,
        text=True,
        shell=False,
    )


class LocalSubprocessRunner:
    """Execute registered commands within an explicit local policy."""

    def __init__(
        self,
        guard: MutationGuard,
        *,
        invoker: ProcessInvoker = _default_invoker,
        output_limit: int = 32_768,
    ) -> None:
        if output_limit < 1:
            raise ValueError("output_limit must be positive")
        self._guard = guard
        self._invoker = invoker
        self._output_limit = output_limit

    def run(self, spec: CommandSpec) -> CommandOutcome:
        """Run one command without a shell and return bounded output."""

        executable = spec.argv[0]
        self._guard.require_command(executable)
        if spec.timeout_seconds > self._guard.policy.max_subprocess_seconds:
            raise ExecutionDeniedError("command timeout exceeds the execution policy maximum")
        environment = dict(os.environ) if spec.inherit_environment else {}
        environment.update(spec.environment)
        completed = self._invoker(
            spec.argv,
            cwd=spec.cwd,
            env=environment,
            timeout=spec.timeout_seconds,
        )
        return CommandOutcome(
            argv=spec.argv,
            return_code=completed.returncode,
            stdout=completed.stdout[-self._output_limit :],
            stderr=completed.stderr[-self._output_limit :],
        )
