"""Tests for local command and callable probe executors."""

import subprocess
from datetime import UTC, datetime

from agentic_harness_testing.contracts import (
    ExecutionContext,
    ProbeDefinition,
    ProbeResult,
    ProbeStatus,
    RunnerKind,
)
from agentic_harness_testing.execution import (
    CallableProbeExecutor,
    CommandProbeExecutor,
    CommandSpec,
    ExecutionPolicy,
    LocalSubprocessRunner,
    MutationGuard,
)

NOW = datetime(2026, 9, 23, tzinfo=UTC)


def _context() -> ExecutionContext:
    return ExecutionContext(
        run_id="run-1",
        plan_digest="a" * 64,
        artifact_root="build/test",
    )


def _probe(kind: RunnerKind, reference: str) -> ProbeDefinition:
    return ProbeDefinition(
        probe_id="probe-1",
        title="probe",
        owner="testing",
        phase="local",
        runner_kind=kind,
        runner_ref=reference,
    )


def test_command_executor_maps_process_outcome_to_probe_result() -> None:
    def invoke(argv, *, cwd, env, timeout):
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    guard = MutationGuard(ExecutionPolicy(allowed_commands=frozenset({"probe"})))
    executor = CommandProbeExecutor(
        {"local:probe": CommandSpec(argv=("probe",))},
        LocalSubprocessRunner(guard, invoker=invoke),
        guard,
        clock=lambda: NOW,
    )

    result = executor.execute(_probe(RunnerKind.COMMAND, "local:probe"), _context())

    assert result.status is ProbeStatus.PASS
    assert result.source_fingerprint == "a" * 64


def test_unknown_command_reference_fails_as_configuration() -> None:
    guard = MutationGuard(ExecutionPolicy(allowed_commands=frozenset({"probe"})))
    executor = CommandProbeExecutor(
        {},
        LocalSubprocessRunner(guard),
        guard,
        clock=lambda: NOW,
    )

    result = executor.execute(_probe(RunnerKind.COMMAND, "missing"), _context())

    assert result.status is ProbeStatus.FAIL
    assert result.failure is not None
    assert result.failure.failure_class.value == "configuration"


def test_callable_executor_requires_result_to_match_probe_and_plan() -> None:
    def callback(probe, context):
        return ProbeResult(
            probe_id=probe.probe_id,
            status=ProbeStatus.PASS,
            summary="passed",
            started_at=NOW,
            ended_at=NOW,
            source_fingerprint=context.plan_digest,
        )

    executor = CallableProbeExecutor(
        {"local:callable": callback},
        MutationGuard(),
        clock=lambda: NOW,
    )

    result = executor.execute(
        _probe(RunnerKind.ADAPTER, "local:callable"),
        _context(),
    )

    assert result.status is ProbeStatus.PASS
