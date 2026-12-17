"""Focused conformance tests for the ownership-based Durable capability."""

from __future__ import annotations

import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentic_harness.execution.durable import (
    BaseDurableConfig,
    BaseTemporalConfig,
    CancelCommand,
    ClaimConflictError,
    CompensationCommand,
    DurableCoordinator,
    DurableExecutionCommand,
    ExternalWait,
    IdempotencyConflictError,
    InMemoryDurableStore,
    InvalidLifecycleTransitionError,
    ProductionProfileError,
    ResumeCommand,
    ReuseDecision,
    ReuseKind,
    ReviewResumeAdapter,
    StaleFencingTokenError,
    StepCheckpoint,
    StepOutcome,
    SuspendCommand,
    validate_production_config,
)
from agentic_harness.execution.durable.replay import deterministic_digest


def _command(
    *,
    execution_id: str = "execution-1",
    request_digest: str = "request-digest-1",
) -> DurableExecutionCommand:
    return DurableExecutionCommand(
        execution_id=execution_id,
        application_ref="application:opaque",
        tenant_ref="tenant:opaque",
        authority_ref="authority:opaque",
        authority_version=1,
        plan_ref="plan:example",
        plan_version="1",
        plan_digest="plan-digest",
        journey_ref="journey-opaque",
        request_digest=request_digest,
    )


class _Transitions:
    def __init__(self, steps: tuple[str, ...]) -> None:
        self.steps = steps
        self.calls: list[tuple[str, frozenset[str]]] = []

    def next_step(
        self,
        execution_id: str,
        completed_steps: frozenset[str],
    ) -> str | None:
        self.calls.append((execution_id, completed_steps))
        return next(
            (step for step in self.steps if step not in completed_steps),
            None,
        )


class _Runner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, int]] = []

    async def run_step(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> StepOutcome:
        self.calls.append((execution_id, step_id, attempt))
        return StepOutcome(
            output_ref=f"output:{step_id}",
            output_digest=f"digest:{step_id}",
            target_ref=f"target:{step_id}",
        )


class _Authority:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def before_start(self, execution_id: str) -> None:
        self.events.append(f"authority:start:{execution_id}")

    def before_step(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> None:
        self.events.append(f"authority:step:{step_id}:{attempt}")

    def before_reuse(
        self,
        execution_id: str,
        step_id: str,
        reuse_kind: ReuseKind,
    ) -> None:
        self.events.append(f"authority:reuse:{step_id}:{reuse_kind.value}")

    def before_completion(self, execution_id: str) -> None:
        self.events.append(f"authority:complete:{execution_id}")


class _CacheReuse:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def evaluate(
        self,
        execution_id: str,
        step_id: str,
        attempt: int,
    ) -> ReuseDecision:
        self.events.append(f"cache:evaluate:{step_id}:{attempt}")
        return ReuseDecision(
            kind=ReuseKind.CACHE,
            output_ref="cache:output",
            output_digest="cache:digest",
        )


async def test_coordinator_consumes_orchestration_transitions_and_runs_steps() -> None:
    store = InMemoryDurableStore()
    runner = _Runner()
    transitions = _Transitions(("extract", "assess"))
    coordinator = DurableCoordinator(
        runner=runner,
        store=store,
        transitions=transitions,
    )

    result = await coordinator.run(_command())

    assert result.status.value == "completed"
    assert runner.calls == [
        ("execution-1", "extract", 1),
        ("execution-1", "assess", 1),
    ]
    assert [completed for _, completed in transitions.calls] == [
        frozenset(),
        frozenset({"extract"}),
        frozenset({"extract", "assess"}),
    ]


async def test_authority_runs_before_cache_reuse_and_completion() -> None:
    events: list[str] = []
    store = InMemoryDurableStore()
    runner = _Runner()
    coordinator = DurableCoordinator(
        runner=runner,
        store=store,
        transitions=_Transitions(("assess",)),
        authority=_Authority(events),
        reuse=_CacheReuse(events),
    )

    await coordinator.run(_command())

    assert runner.calls == []
    assert events == [
        "authority:start:execution-1",
        "authority:step:assess:1",
        "cache:evaluate:assess:1",
        "authority:reuse:assess:cache",
        "authority:complete:execution-1",
    ]
    assert store.checkpoints("execution-1")[0].source == "cache"


async def test_completed_checkpoint_is_reauthorized_before_terminal_result() -> None:
    events: list[str] = []
    store = InMemoryDurableStore()
    transitions = _Transitions(("one",))
    coordinator = DurableCoordinator(
        runner=_Runner(),
        store=store,
        transitions=transitions,
        authority=_Authority(events),
    )
    await coordinator.run(_command())

    events.clear()
    result = await coordinator.run(_command())

    assert result.status.value == "completed"
    assert events == [
        "authority:start:execution-1",
        "authority:reuse:one:completed",
        "authority:complete:execution-1",
    ]


def test_local_claims_reject_concurrency_and_stale_fencing_tokens() -> None:
    store = InMemoryDurableStore()
    command = _command()
    store.start(command)
    now = datetime.now(UTC)
    first = store.claim_step(
        command.execution_id,
        "extract",
        1,
        "worker:a",
        now,
    )
    with pytest.raises(ClaimConflictError):
        store.claim_step(
            command.execution_id,
            "extract",
            1,
            "worker:b",
            now + timedelta(seconds=1),
        )

    second = store.claim_step(
        command.execution_id,
        "extract",
        1,
        "worker:b",
        first.lease_expires_at + timedelta(microseconds=1),
    )
    assert second.fencing_token == first.fencing_token + 1

    stale_checkpoint = StepCheckpoint(
        execution_id=command.execution_id,
        step_id="extract",
        attempt=1,
        plan_version=command.plan_version,
        input_digest="input",
        target_ref="target:extract",
        completed_at=datetime.now(UTC),
        fencing_token=first.fencing_token,
    )
    with pytest.raises(StaleFencingTokenError):
        store.commit_checkpoint(stale_checkpoint, first)


async def test_review_resume_adapter_is_structural_and_reference_only() -> None:
    commands = []

    class _Port:
        async def resume(self, command) -> None:
            commands.append(command)

    adapter = ReviewResumeAdapter(_Port())

    class _Resolution:
        review_ref = "review-1"
        subject_ref = "subject-1"
        workflow_ref = "workflow-1"
        decision_ref = "decision-1"
        resolution_version = 1
        idempotency_digest = "digest-1"

    await adapter.resume(_Resolution())

    assert len(commands) == 1
    command = commands[0]
    assert command.execution_id == "subject-1"
    assert command.journey_ref == "workflow-1"
    assert command.external_ref == "review-1"
    assert command.resolution_ref == "decision-1"
    assert command.resolution_version == 1
    assert command.idempotency_key == "digest-1"
    assert len(command.request_digest) == 64


def test_attempts_are_scoped_per_step() -> None:
    store = InMemoryDurableStore()
    command = _command()
    store.start(command)

    first = store.record_attempt(
        command.execution_id,
        "extract",
        "timeout",
        "digest-1",
        True,
    )
    second = store.record_attempt(
        command.execution_id,
        "assess",
        "timeout",
        "digest-2",
        True,
    )

    assert first.attempt == 1
    assert second.attempt == 1
    assert store.attempt_count(command.execution_id, "extract") == 1
    assert store.attempt_count(command.execution_id, "assess") == 1


def test_checkpoint_requires_output_reference_and_digest_as_a_pair() -> None:
    with pytest.raises(
        ValueError,
        match="output_ref and output_digest must be provided together",
    ):
        StepCheckpoint(
            execution_id="execution-1",
            step_id="extract",
            attempt=1,
            plan_version="1",
            input_digest="input",
            target_ref="target:extract",
            completed_at=datetime.now(UTC),
            output_ref="output:opaque",
        )


def test_start_and_lifecycle_commands_are_idempotent_and_digest_bound() -> None:
    store = InMemoryDurableStore()
    command = _command()
    assert store.start(command) == store.start(command)
    with pytest.raises(IdempotencyConflictError):
        store.start(_command(request_digest="different-request"))

    now = datetime.now(UTC)
    suspend = SuspendCommand(
        execution_id=command.execution_id,
        reason="external-wait",
        external_ref="review:opaque",
        idempotency_key="suspend-1",
        request_digest="suspend-digest",
    )
    wait = ExternalWait(
        execution_id=command.execution_id,
        step_id="review",
        reason="human-review",
        external_ref="review:opaque",
        expires_at=now + timedelta(hours=1),
        idempotency_key="wait-1",
    )
    assert store.suspend(suspend, wait) == store.suspend(suspend, wait)

    resume = ResumeCommand(
        execution_id=command.execution_id,
        journey_ref="journey-1",
        external_ref="review:opaque",
        resolution_ref="decision:opaque",
        resolution_version=1,
        idempotency_key="resume-1",
        request_digest="resume-digest",
    )
    assert store.resume(resume) == store.resume(resume)

    cancel = CancelCommand(
        execution_id=command.execution_id,
        reason_ref="reason:opaque",
        idempotency_key="cancel-1",
        request_digest="cancel-digest",
    )
    assert store.cancel(cancel) == store.cancel(cancel)

    compensation_store = InMemoryDurableStore()
    compensation_command = _command(execution_id="compensation-execution")
    compensation_store.start(compensation_command)
    compensation = CompensationCommand(
        execution_id=compensation_command.execution_id,
        compensation_ref="compensation:opaque",
        idempotency_key="compensate-1",
        request_digest="compensate-digest",
    )
    assert compensation_store.compensate(compensation) == compensation_store.compensate(
        compensation
    )


def test_terminal_lifecycle_operations_use_explicit_fail_closed_states() -> None:
    completed_store = InMemoryDurableStore()
    completed = _command(execution_id="completed-execution")
    completed_store.start(completed)
    completed_store.complete(completed.execution_id)

    with pytest.raises(InvalidLifecycleTransitionError):
        completed_store.cancel(
            CancelCommand(
                execution_id=completed.execution_id,
                reason_ref="reason:opaque",
                idempotency_key="cancel-completed",
                request_digest="cancel-completed-digest",
            )
        )
    with pytest.raises(InvalidLifecycleTransitionError):
        completed_store.compensate(
            CompensationCommand(
                execution_id=completed.execution_id,
                compensation_ref="compensation:opaque",
                idempotency_key="compensate-completed",
                request_digest="compensate-completed-digest",
            )
        )
    with pytest.raises(InvalidLifecycleTransitionError):
        completed_store.dead_letter(completed.execution_id, "extract")

    dead_letter_store = InMemoryDurableStore()
    dead_lettered = _command(execution_id="dead-lettered-execution")
    dead_letter_store.start(dead_lettered)
    dead_letter_store.dead_letter(dead_lettered.execution_id, "extract")
    with pytest.raises(InvalidLifecycleTransitionError):
        dead_letter_store.cancel(
            CancelCommand(
                execution_id=dead_lettered.execution_id,
                reason_ref="reason:opaque",
                idempotency_key="cancel-dead-letter",
                request_digest="cancel-dead-letter-digest",
            )
        )
    with pytest.raises(InvalidLifecycleTransitionError):
        dead_letter_store.compensate(
            CompensationCommand(
                execution_id=dead_lettered.execution_id,
                compensation_ref="compensation:opaque",
                idempotency_key="compensate-dead-letter",
                request_digest="compensate-dead-letter-digest",
            )
        )


def test_production_profile_fails_closed_and_accepts_complete_security() -> None:
    with pytest.raises(ProductionProfileError):
        validate_production_config(
            BaseDurableConfig(enabled=True, backend="temporal"),
            BaseTemporalConfig(),
        )

    validate_production_config(
        BaseDurableConfig(
            enabled=True,
            backend="temporal",
            resume_enabled=True,
        ),
        BaseTemporalConfig(
            tls_enabled=True,
            tls_server_name="temporal.internal",
            server_ca_secret="secret:ca",
            client_cert_secret="secret:cert",
            client_key_secret="secret:key",
            codec_enabled=True,
            codec_key_secret="secret:codec",
            auth_token_secret="secret:token",
            worker_deployment_name="durable-worker",
            worker_build_id="git-sha",
            failure_payload_encryption_enabled=True,
        ),
    )


def test_deterministic_digest_is_stable_across_mapping_order() -> None:
    assert deterministic_digest({"a": 1, "b": 2}) == deterministic_digest({"b": 2, "a": 1})


def test_runtime_distribution_declares_durable_provider_extras() -> None:
    repository = Path(__file__).resolve().parents[3]
    pyproject = tomllib.loads((repository / "sdk/runtime/pyproject.toml").read_text())

    assert pyproject["project"]["name"] == "aigp-agentic-harness"
    assert pyproject["project"]["optional-dependencies"]["temporal"] == [
        "temporalio>=1.33.0",
        "cryptography>=50.0.0",
    ]
    assert pyproject["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == [
        "src/agentic_harness"
    ]
