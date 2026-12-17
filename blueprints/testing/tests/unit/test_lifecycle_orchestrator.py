"""Tests for resumable certification lifecycle orchestration."""

from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from agentic_harness_testing.contracts import (
    CertificationPlan,
    ExecutionContext,
    LeaseRequest,
    PlanRequest,
    ProbeDefinition,
    ProbeResult,
    ProbeStatus,
    RunnerKind,
    SideEffectClass,
)
from agentic_harness_testing.lifecycle import (
    InMemoryLeasePort,
    InMemoryResumeStore,
    LeaseUnavailableError,
    LifecycleOrchestrator,
    LifecyclePolicy,
    ResumeSnapshot,
)

NOW = datetime(2026, 9, 23, tzinfo=UTC)


def _probe(
    probe_id: str,
    *,
    dependencies: tuple[str, ...] = (),
    side_effect: SideEffectClass = SideEffectClass.NONE,
    continue_on_degraded: bool = False,
) -> ProbeDefinition:
    return ProbeDefinition(
        probe_id=probe_id,
        title=probe_id,
        owner="testing",
        phase="local",
        dependencies=dependencies,
        runner_kind=RunnerKind.ADAPTER,
        runner_ref=probe_id,
        side_effect=side_effect,
        continue_on_degraded=continue_on_degraded,
        idempotency_key_ref=(
            f"idempotency:{probe_id}"
            if side_effect in {SideEffectClass.AWS_MUTATION, SideEffectClass.BUSINESS}
            else None
        ),
    )


def _plan(*probes: ProbeDefinition) -> CertificationPlan:
    return CertificationPlan(
        plan_id="plan-1",
        request=PlanRequest(request_id="request-1", profile="local"),
        probes=probes,
        source_fingerprint="source",
    )


def _context(plan: CertificationPlan, *, apply: bool = False) -> ExecutionContext:
    return ExecutionContext(
        run_id="run-1",
        plan_digest=plan.digest,
        apply=apply,
        artifact_root="build/test",
    )


class _Executor:
    def __init__(self, statuses: dict[str, ProbeStatus] | None = None) -> None:
        self.calls: list[str] = []
        self.statuses = statuses or {}

    def execute(self, probe, context):
        self.calls.append(probe.probe_id)
        status = self.statuses.get(probe.probe_id, ProbeStatus.PASS)
        if status is ProbeStatus.FAIL:
            raise RuntimeError("isolated failure")
        return ProbeResult(
            probe_id=probe.probe_id,
            status=status,
            summary="completed",
            started_at=NOW,
            ended_at=NOW,
            source_fingerprint=context.plan_digest,
        )


def test_orchestrator_checkpoints_results_and_resumes_passed_probe() -> None:
    plan = _plan(_probe("first"), _probe("second", dependencies=("first",)))
    store = InMemoryResumeStore()
    store.save(
        ResumeSnapshot(
            run_id="run-1",
            plan_digest=plan.digest,
            results=(
                ProbeResult(
                    probe_id="first",
                    status=ProbeStatus.PASS,
                    summary="already passed",
                    started_at=NOW,
                    ended_at=NOW,
                    source_fingerprint=plan.digest,
                ),
            ),
        )
    )
    executor = _Executor()
    orchestrator = LifecycleOrchestrator(
        executor=executor,
        resume_store=store,
        clock=lambda: NOW,
    )

    outcome = orchestrator.run(plan, _context(plan))

    assert executor.calls == ["second"]
    assert outcome.summary.status is ProbeStatus.PASS
    assert tuple(result.probe_id for result in outcome.results) == ("first", "second")


def test_orchestrator_reconsiders_prior_not_run_state_on_resume() -> None:
    plan = _plan(_probe("first"), _probe("second", dependencies=("first",)))
    store = InMemoryResumeStore()
    store.save(
        ResumeSnapshot(
            run_id="run-1",
            plan_digest=plan.digest,
            results=(
                ProbeResult(
                    probe_id="first",
                    status=ProbeStatus.PASS,
                    summary="already passed",
                    started_at=NOW,
                    ended_at=NOW,
                    source_fingerprint=plan.digest,
                ),
                ProbeResult(
                    probe_id="second",
                    status=ProbeStatus.NOT_RUN,
                    summary="previously blocked",
                    started_at=NOW,
                    ended_at=NOW,
                    source_fingerprint=plan.digest,
                    attempts=0,
                ),
            ),
        )
    )
    executor = _Executor()
    orchestrator = LifecycleOrchestrator(
        executor=executor,
        resume_store=store,
        clock=lambda: NOW,
    )

    outcome = orchestrator.run(plan, _context(plan))

    assert executor.calls == ["second"]
    assert outcome.results[1].status is ProbeStatus.PASS


def test_orchestrator_fails_closed_and_skips_remaining_work() -> None:
    plan = _plan(_probe("first"), _probe("second", dependencies=("first",)))
    executor = _Executor({"first": ProbeStatus.FAIL})
    orchestrator = LifecycleOrchestrator(
        executor=executor,
        resume_store=InMemoryResumeStore(),
        clock=lambda: NOW,
    )

    outcome = orchestrator.run(plan, _context(plan))

    assert executor.calls == ["first"]
    assert outcome.summary.status is ProbeStatus.FAIL
    assert outcome.results[1].status is ProbeStatus.SKIP


def test_strict_collectors_can_finish_before_summary_enforces_failure() -> None:
    plan = _plan(
        _probe("collector", continue_on_degraded=True),
        _probe("summary", dependencies=("collector",)),
    )
    executor = _Executor(
        {
            "collector": ProbeStatus.DEGRADED,
            "summary": ProbeStatus.FAIL,
        }
    )
    context = _context(plan).model_copy(update={"strict": True})

    outcome = LifecycleOrchestrator(
        executor=executor,
        resume_store=InMemoryResumeStore(),
        clock=lambda: NOW,
    ).run(plan, context)

    assert executor.calls == ["collector", "summary"]
    assert outcome.results[0].status is ProbeStatus.DEGRADED
    assert outcome.results[1].status is ProbeStatus.FAIL
    assert outcome.summary.status is ProbeStatus.FAIL


def test_strict_ordinary_degradation_remains_blocking() -> None:
    plan = _plan(
        _probe("probe"),
        _probe("dependent", dependencies=("probe",)),
    )
    executor = _Executor({"probe": ProbeStatus.DEGRADED})
    context = _context(plan).model_copy(update={"strict": True})

    outcome = LifecycleOrchestrator(
        executor=executor,
        resume_store=InMemoryResumeStore(),
        clock=lambda: NOW,
    ).run(plan, context)

    assert executor.calls == ["probe"]
    assert outcome.results[1].status is ProbeStatus.SKIP


def test_mutating_plan_requires_explicit_lease_then_releases_it() -> None:
    plan = _plan(_probe("mutate", side_effect=SideEffectClass.AWS_MUTATION))
    lease_port = InMemoryLeasePort(clock=lambda: NOW)
    orchestrator = LifecycleOrchestrator(
        executor=_Executor(),
        resume_store=InMemoryResumeStore(),
        lease_port=lease_port,
        clock=lambda: NOW,
    )

    with pytest.raises(ValueError, match="apply"):
        orchestrator.run(plan, _context(plan))

    with pytest.raises(ValueError, match="lease"):
        orchestrator.run(plan, _context(plan, apply=True))

    outcome = orchestrator.run(
        plan,
        _context(plan, apply=True),
        lease_request=LeaseRequest(
            lease_id="lease-1",
            owner="testing",
            resource_key="deployment",
            ttl_seconds=30,
        ),
    )

    assert outcome.summary.status is ProbeStatus.PASS
    reacquired = lease_port.acquire(
        LeaseRequest(
            lease_id="lease-2",
            owner="testing",
            resource_key="deployment",
            ttl_seconds=30,
        )
    )
    assert reacquired.fencing_token == 2


def test_blocking_mutation_is_continuously_heartbeated_before_ttl_expiry() -> None:
    plan = _plan(_probe("mutate", side_effect=SideEffectClass.AWS_MUTATION))
    clock = [NOW]
    heartbeat_completed = Event()

    class RecordingLeasePort:
        def __init__(self) -> None:
            self.delegate = InMemoryLeasePort(clock=lambda: clock[0])
            self.heartbeats = 0

        def acquire(self, request):
            return self.delegate.acquire(request)

        def heartbeat(self, lease):
            renewed = self.delegate.heartbeat(lease)
            self.heartbeats += 1
            heartbeat_completed.set()
            return renewed

        def release(self, lease):
            self.delegate.release(lease)

    class OneHeartbeatWait:
        def __init__(self) -> None:
            self.delays: list[float] = []

        def __call__(self, stop, delay):
            self.delays.append(delay)
            if len(self.delays) == 1:
                clock[0] += timedelta(seconds=delay)
                return False
            return stop.wait(delay)

    leases = RecordingLeasePort()

    class BlockingExecutor(_Executor):
        def execute(self, probe, context):
            assert heartbeat_completed.wait(timeout=1)
            clock[0] = NOW + timedelta(seconds=31)
            with pytest.raises(LeaseUnavailableError):
                leases.delegate.acquire(
                    LeaseRequest(
                        lease_id="lease-2",
                        owner="contender",
                        resource_key="deployment",
                        ttl_seconds=30,
                    )
                )
            return super().execute(probe, context)

    heartbeat_wait = OneHeartbeatWait()
    outcome = LifecycleOrchestrator(
        executor=BlockingExecutor(),
        resume_store=InMemoryResumeStore(),
        lease_port=leases,
        clock=lambda: clock[0],
        heartbeat_wait=heartbeat_wait,
    ).run(
        plan,
        _context(plan, apply=True),
        lease_request=LeaseRequest(
            lease_id="lease-1",
            owner="testing",
            resource_key="deployment",
            ttl_seconds=30,
        ),
    )

    assert outcome.summary.status is ProbeStatus.PASS
    assert leases.heartbeats == 1
    assert heartbeat_wait.delays[0] == 10


def test_lease_loss_invalidates_success_checkpoint_and_blocks_next_mutation() -> None:
    plan = _plan(
        _probe("first", side_effect=SideEffectClass.AWS_MUTATION),
        _probe("second", side_effect=SideEffectClass.AWS_MUTATION),
    )
    clock = [NOW]
    heartbeat_failed = Event()
    store = InMemoryResumeStore()

    class RecordingLeasePort:
        def __init__(self) -> None:
            self.delegate = InMemoryLeasePort(clock=lambda: clock[0])

        def acquire(self, request):
            return self.delegate.acquire(request)

        def heartbeat(self, lease):
            try:
                return self.delegate.heartbeat(lease)
            except Exception:
                heartbeat_failed.set()
                raise

        def release(self, lease):
            self.delegate.release(lease)

    class ExpiringWait:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self, stop, delay):
            self.calls += 1
            if self.calls == 1:
                clock[0] = NOW + timedelta(seconds=31)
                return False
            return stop.wait(delay)

    class BlockingExecutor(_Executor):
        def execute(self, probe, context):
            assert heartbeat_failed.wait(timeout=1)
            return super().execute(probe, context)

    executor = BlockingExecutor()
    outcome = LifecycleOrchestrator(
        executor=executor,
        resume_store=store,
        lease_port=RecordingLeasePort(),
        policy=LifecyclePolicy(fail_fast=False),
        clock=lambda: clock[0],
        heartbeat_wait=ExpiringWait(),
    ).run(
        plan,
        _context(plan, apply=True),
        lease_request=LeaseRequest(
            lease_id="lease-1",
            owner="testing",
            resource_key="deployment",
            ttl_seconds=30,
        ),
    )

    assert executor.calls == ["first"]
    assert outcome.summary.status is ProbeStatus.FAIL
    assert outcome.results[0].status is ProbeStatus.FAIL
    assert "lease heartbeat failed" in outcome.results[0].summary
    assert outcome.results[1].status is ProbeStatus.NOT_RUN
    snapshot = store.load("run-1")
    assert snapshot is not None
    assert snapshot.results[0].status is ProbeStatus.FAIL


def test_release_failure_annotates_but_does_not_mask_primary_exception() -> None:
    plan = _plan(_probe("mutate", side_effect=SideEffectClass.AWS_MUTATION))

    class PrimaryFailure(RuntimeError):
        pass

    class ReleaseFailure(RuntimeError):
        pass

    class FailingStore(InMemoryResumeStore):
        def save(self, snapshot):
            raise PrimaryFailure("checkpoint failed")

    class FailingReleasePort:
        def __init__(self) -> None:
            self.delegate = InMemoryLeasePort(clock=lambda: NOW)

        def acquire(self, request):
            return self.delegate.acquire(request)

        def heartbeat(self, lease):
            return self.delegate.heartbeat(lease)

        def release(self, lease):
            raise ReleaseFailure("release failed")

    with pytest.raises(PrimaryFailure, match="checkpoint failed") as caught:
        LifecycleOrchestrator(
            executor=_Executor(),
            resume_store=FailingStore(),
            lease_port=FailingReleasePort(),
            clock=lambda: NOW,
        ).run(
            plan,
            _context(plan, apply=True),
            lease_request=LeaseRequest(
                lease_id="lease-1",
                owner="testing",
                resource_key="deployment",
                ttl_seconds=30,
            ),
        )

    assert caught.value.__notes__ == [
        "mutation lease release also failed: ReleaseFailure: release failed"
    ]


def test_release_failure_without_primary_exception_fails_closed() -> None:
    plan = _plan(_probe("mutate", side_effect=SideEffectClass.AWS_MUTATION))

    class ReleaseFailure(RuntimeError):
        pass

    class FailingReleasePort:
        def __init__(self) -> None:
            self.delegate = InMemoryLeasePort(clock=lambda: NOW)

        def acquire(self, request):
            return self.delegate.acquire(request)

        def heartbeat(self, lease):
            return self.delegate.heartbeat(lease)

        def release(self, lease):
            raise ReleaseFailure("release failed")

    with pytest.raises(ReleaseFailure, match="release failed"):
        LifecycleOrchestrator(
            executor=_Executor(),
            resume_store=InMemoryResumeStore(),
            lease_port=FailingReleasePort(),
            clock=lambda: NOW,
        ).run(
            plan,
            _context(plan, apply=True),
            lease_request=LeaseRequest(
                lease_id="lease-1",
                owner="testing",
                resource_key="deployment",
                ttl_seconds=30,
            ),
        )


def test_resume_only_reuses_a_valid_plan_prefix() -> None:
    plan = _plan(_probe("first"), _probe("second"))
    store = InMemoryResumeStore()
    store.save(
        ResumeSnapshot(
            run_id="run-1",
            plan_digest=plan.digest,
            results=(
                ProbeResult(
                    probe_id="second",
                    status=ProbeStatus.PASS,
                    summary="out of sequence",
                    started_at=NOW,
                    ended_at=NOW,
                    source_fingerprint=plan.digest,
                ),
            ),
        )
    )
    executor = _Executor()
    orchestrator = LifecycleOrchestrator(
        executor=executor,
        resume_store=store,
        clock=lambda: NOW,
    )

    outcome = orchestrator.run(plan, _context(plan))

    assert executor.calls == ["first", "second"]
    assert tuple(result.probe_id for result in outcome.results) == ("first", "second")
