"""Composable local probe executors."""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable, Mapping
from datetime import datetime

from agentic_harness_testing.contracts import (
    ExecutionContext,
    FailureClass,
    FailureClassification,
    ProbeDefinition,
    ProbeResult,
    ProbeStatus,
    RunnerKind,
    utc_now,
)
from agentic_harness_testing.execution.policy import ExecutionDeniedError, MutationGuard
from agentic_harness_testing.execution.subprocess import CommandSpec, LocalSubprocessRunner

ProbeCallable = Callable[[ProbeDefinition, ExecutionContext], ProbeResult]
Clock = Callable[[], datetime]


def _failure(
    probe: ProbeDefinition,
    *,
    started_at: datetime,
    ended_at: datetime,
    source_fingerprint: str,
    failure_class: FailureClass,
    summary: str,
) -> ProbeResult:
    safe_summary = summary[:2048] or "probe execution failed"
    digest = hashlib.sha256(
        f"{failure_class.value}:{probe.probe_id}:{safe_summary}".encode()
    ).hexdigest()
    return ProbeResult(
        probe_id=probe.probe_id,
        status=ProbeStatus.FAIL,
        summary=safe_summary,
        started_at=started_at,
        ended_at=ended_at,
        source_fingerprint=source_fingerprint,
        failure=FailureClassification(
            failure_class=failure_class,
            owner=probe.owner,
            fingerprint=digest,
            summary=safe_summary,
        ),
    )


class CommandProbeExecutor:
    """Execute command probes resolved from an injected command registry."""

    def __init__(
        self,
        commands: Mapping[str, CommandSpec],
        runner: LocalSubprocessRunner,
        guard: MutationGuard,
        *,
        clock: Clock = utc_now,
    ) -> None:
        self._commands = dict(commands)
        self._runner = runner
        self._guard = guard
        self._clock = clock

    def execute(self, probe: ProbeDefinition, context: ExecutionContext) -> ProbeResult:
        started_at = self._clock()
        try:
            if probe.runner_kind is not RunnerKind.COMMAND:
                raise ValueError("command executor only accepts command probes")
            self._guard.require(probe, context)
            spec = self._commands.get(probe.runner_ref)
            if spec is None:
                raise KeyError(f"unknown command reference: {probe.runner_ref}")
            outcome = self._runner.run(spec)
        except ExecutionDeniedError as exc:
            return _failure(
                probe,
                started_at=started_at,
                ended_at=self._clock(),
                source_fingerprint=context.plan_digest,
                failure_class=FailureClass.AUTHORIZATION,
                summary=str(exc),
            )
        except (KeyError, ValueError) as exc:
            return _failure(
                probe,
                started_at=started_at,
                ended_at=self._clock(),
                source_fingerprint=context.plan_digest,
                failure_class=FailureClass.CONFIGURATION,
                summary=str(exc),
            )
        except (OSError, subprocess.TimeoutExpired, TimeoutError) as exc:
            return _failure(
                probe,
                started_at=started_at,
                ended_at=self._clock(),
                source_fingerprint=context.plan_digest,
                failure_class=FailureClass.APPLICATION,
                summary=f"local command failed: {type(exc).__name__}",
            )

        ended_at = self._clock()
        if outcome.succeeded:
            return ProbeResult(
                probe_id=probe.probe_id,
                status=ProbeStatus.PASS,
                summary="local command completed successfully",
                started_at=started_at,
                ended_at=ended_at,
                source_fingerprint=context.plan_digest,
            )
        return _failure(
            probe,
            started_at=started_at,
            ended_at=ended_at,
            source_fingerprint=context.plan_digest,
            failure_class=FailureClass.APPLICATION,
            summary=f"local command exited with status {outcome.return_code}",
        )


class CallableProbeExecutor:
    """Execute Python/adaptor probes through an injected callable registry."""

    def __init__(
        self,
        callables: Mapping[str, ProbeCallable],
        guard: MutationGuard,
        *,
        clock: Clock = utc_now,
    ) -> None:
        self._callables = dict(callables)
        self._guard = guard
        self._clock = clock

    def execute(self, probe: ProbeDefinition, context: ExecutionContext) -> ProbeResult:
        started_at = self._clock()
        try:
            if probe.runner_kind not in {RunnerKind.PYTHON, RunnerKind.ADAPTER}:
                raise ValueError("callable executor only accepts Python or adapter probes")
            self._guard.require(probe, context)
            callback = self._callables.get(probe.runner_ref)
            if callback is None:
                raise KeyError(f"unknown callable reference: {probe.runner_ref}")
            result = callback(probe, context)
            if result.probe_id != probe.probe_id:
                raise ValueError("callable returned a result for a different probe")
            if result.source_fingerprint != context.plan_digest:
                raise ValueError("callable result is not bound to the current plan")
            return result
        except ExecutionDeniedError as exc:
            failure_class = FailureClass.AUTHORIZATION
            summary = str(exc)
        except (KeyError, ValueError) as exc:
            failure_class = FailureClass.CONFIGURATION
            summary = str(exc)
        except Exception as exc:  # adapters are an isolation boundary
            failure_class = FailureClass.APPLICATION
            summary = f"local callable failed: {type(exc).__name__}"
        return _failure(
            probe,
            started_at=started_at,
            ended_at=self._clock(),
            source_fingerprint=context.plan_digest,
            failure_class=failure_class,
            summary=summary,
        )


class LocalProbeExecutor:
    """Dispatch local probes by their immutable runner kind."""

    def __init__(
        self,
        *,
        command: CommandProbeExecutor,
        callable_: CallableProbeExecutor,
    ) -> None:
        self._command = command
        self._callable = callable_

    def execute(self, probe: ProbeDefinition, context: ExecutionContext) -> ProbeResult:
        if probe.runner_kind is RunnerKind.COMMAND:
            return self._command.execute(probe, context)
        return self._callable.execute(probe, context)
