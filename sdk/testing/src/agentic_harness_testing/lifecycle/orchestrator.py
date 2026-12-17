"""Sequential, resumable lifecycle orchestration for certification plans."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from threading import Event, Lock, Thread

from agentic_harness_testing.contracts import (
    CertificationPlan,
    EvidenceStore,
    ExecutionContext,
    FailureClass,
    FailureClassification,
    Lease,
    LeasePort,
    LeaseRequest,
    ProbeDefinition,
    ProbeExecutor,
    ProbeResult,
    ProbeStatus,
    ResourceManifest,
    RunSummary,
    SideEffectClass,
    utc_now,
)
from agentic_harness_testing.lifecycle.leases import StaleLeaseError
from agentic_harness_testing.lifecycle.resources import merge_resource_manifest
from agentic_harness_testing.lifecycle.state import ResumeSnapshot, ResumeStore

HeartbeatWait = Callable[[Event, float], bool]


def _wait_for_stop(stop: Event, delay_seconds: float) -> bool:
    """Wait for shutdown, returning ``True`` when the worker should stop."""

    return stop.wait(delay_seconds)


class _LeaseHeartbeatGuard:
    """Continuously renew one lease while a mutating probe is in flight."""

    def __init__(
        self,
        *,
        lease_port: LeasePort,
        lease: Lease,
        interval_seconds: float,
        ttl_seconds: int,
        wait: HeartbeatWait,
    ) -> None:
        if not 0 < interval_seconds < ttl_seconds:
            raise ValueError("heartbeat interval must be positive and below the lease TTL")
        self._lease_port = lease_port
        self._lease = lease
        self._interval_seconds = interval_seconds
        self._wait = wait
        self._stop = Event()
        self._lock = Lock()
        self._failure: Exception | None = None
        self._thread = Thread(
            target=self._run,
            name=f"lease-heartbeat-{lease.lease_id}",
            daemon=True,
        )

    def __enter__(self) -> _LeaseHeartbeatGuard:
        self._thread.start()
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            with self._lock:
                self._failure = self._failure or RuntimeError(
                    "mutation lease heartbeat worker did not stop"
                )

    @property
    def lease(self) -> Lease:
        with self._lock:
            return self._lease

    @property
    def failure(self) -> Exception | None:
        with self._lock:
            return self._failure

    def _run(self) -> None:
        while not self._wait(self._stop, self._interval_seconds):
            with self._lock:
                lease = self._lease
            try:
                renewed = self._lease_port.heartbeat(lease)
            except Exception as error:  # lease ports are an injected isolation boundary
                with self._lock:
                    self._failure = error
                self._stop.set()
                return
            with self._lock:
                self._lease = renewed


@dataclass(frozen=True, slots=True)
class LifecyclePolicy:
    """Execution semantics that do not grant mutation capabilities."""

    fail_fast: bool = True
    require_mutation_lease: bool = True
    reuse_degraded_results: bool = False


@dataclass(frozen=True, slots=True)
class LifecycleOutcome:
    """Completed run summary and ordered immutable probe results."""

    summary: RunSummary
    results: tuple[ProbeResult, ...]


class LifecycleOrchestrator:
    """Run a plan through injected execution, evidence, lease, and state ports."""

    def __init__(
        self,
        *,
        executor: ProbeExecutor,
        resume_store: ResumeStore,
        evidence_store: EvidenceStore | None = None,
        lease_port: LeasePort | None = None,
        policy: LifecyclePolicy | None = None,
        clock: Callable[[], datetime] = utc_now,
        heartbeat_wait: HeartbeatWait = _wait_for_stop,
    ) -> None:
        self._executor = executor
        self._resume_store = resume_store
        self._evidence_store = evidence_store
        self._lease_port = lease_port
        self._policy = policy or LifecyclePolicy()
        self._clock = clock
        self._heartbeat_wait = heartbeat_wait

    def run(
        self,
        plan: CertificationPlan,
        context: ExecutionContext,
        *,
        lease_request: LeaseRequest | None = None,
        max_probes: int | None = None,
    ) -> LifecycleOutcome:
        """Execute or resume one exact plan and checkpoint every result."""

        if context.plan_digest != plan.digest:
            raise ValueError("execution context does not match the certification plan")
        if max_probes is not None and max_probes < 1:
            raise ValueError("max_probes must be at least one")
        started_at = self._clock()
        snapshot = self._resume_store.load(context.run_id)
        results = self._resume_results(plan, context, snapshot=snapshot)
        result_by_id = {result.probe_id: result for result in results}
        probe_by_id = {probe.probe_id: probe for probe in plan.probes}
        resources = (
            snapshot.resources
            if snapshot is not None and snapshot.resources is not None
            else ResourceManifest(run_id=context.run_id)
        )
        lease = None
        lease_lost = False
        mutation_attempts = 0
        attempted = 0
        primary_error: BaseException | None = None

        try:
            failed = any(
                self._is_blocking_failure(
                    result,
                    probe_by_id[result.probe_id],
                    strict=context.strict,
                )
                for result in results
            )
            for probe in plan.probes:
                if probe.probe_id in result_by_id:
                    continue
                if max_probes is not None and attempted >= max_probes:
                    break
                attempted += 1
                now = self._clock()
                if not probe.applicability.applicable:
                    result = ProbeResult(
                        probe_id=probe.probe_id,
                        status=ProbeStatus.NOT_APPLICABLE,
                        summary=probe.applicability.reason or "probe is not applicable",
                        started_at=now,
                        ended_at=now,
                        source_fingerprint=plan.digest,
                        attempts=0,
                    )
                elif self._blocked_by_dependency(
                    probe.dependencies,
                    result_by_id,
                    probe_by_id,
                    context,
                ):
                    result = ProbeResult(
                        probe_id=probe.probe_id,
                        status=ProbeStatus.SKIP,
                        summary="dependency did not complete successfully",
                        started_at=now,
                        ended_at=now,
                        source_fingerprint=plan.digest,
                        attempts=0,
                    )
                elif failed and self._policy.fail_fast and not probe.always_run:
                    result = ProbeResult(
                        probe_id=probe.probe_id,
                        status=ProbeStatus.NOT_RUN,
                        summary="not run after an earlier failure",
                        started_at=now,
                        ended_at=now,
                        source_fingerprint=plan.digest,
                        attempts=0,
                    )
                else:
                    mutates = probe.side_effect in {
                        SideEffectClass.AWS_MUTATION,
                        SideEffectClass.BUSINESS,
                    }
                    if mutates:
                        if not context.apply:
                            raise ValueError(
                                "mutating plans require an execution context with apply enabled"
                            )
                        if lease_lost:
                            result = ProbeResult(
                                probe_id=probe.probe_id,
                                status=ProbeStatus.NOT_RUN,
                                summary="not run after mutation lease loss",
                                started_at=now,
                                ended_at=now,
                                source_fingerprint=plan.digest,
                                attempts=0,
                            )
                        else:
                            if self._policy.require_mutation_lease and lease is None:
                                if self._lease_port is None or lease_request is None:
                                    raise ValueError(
                                        "mutating plans require an explicit lease port and request"
                                    )
                                lease = self._lease_port.acquire(lease_request)
                            if lease is None or self._lease_port is None or lease_request is None:
                                result = self._execute_safely(probe, context)
                            else:
                                preflight_failure = None
                                if mutation_attempts:
                                    try:
                                        lease = self._lease_port.heartbeat(lease)
                                    except Exception as error:
                                        preflight_failure = error
                                if preflight_failure is not None:
                                    lease_lost = True
                                    result = self._fenced_result(
                                        ProbeResult(
                                            probe_id=probe.probe_id,
                                            status=ProbeStatus.PASS,
                                            summary="mutation was not started",
                                            started_at=now,
                                            ended_at=now,
                                            source_fingerprint=plan.digest,
                                            attempts=0,
                                        ),
                                        probe=probe,
                                        error=preflight_failure,
                                    )
                                else:
                                    interval = lease_request.ttl_seconds / 3
                                    with _LeaseHeartbeatGuard(
                                        lease_port=self._lease_port,
                                        lease=lease,
                                        interval_seconds=interval,
                                        ttl_seconds=lease_request.ttl_seconds,
                                        wait=self._heartbeat_wait,
                                    ) as heartbeat:
                                        result = self._execute_safely(probe, context)
                                    lease = heartbeat.lease
                                    if heartbeat.failure is not None:
                                        lease_lost = True
                                        result = self._fenced_result(
                                            result,
                                            probe=probe,
                                            error=heartbeat.failure,
                                        )
                            mutation_attempts += 1
                    else:
                        result = self._execute_safely(probe, context)

                results.append(result)
                result_by_id[result.probe_id] = result
                resources = merge_resource_manifest(resources, result.resources)
                failed = failed or self._is_blocking_failure(
                    result,
                    probe,
                    strict=context.strict,
                )
                if self._evidence_store is not None:
                    self._evidence_store.write(result)
                self._resume_store.save(
                    ResumeSnapshot(
                        run_id=context.run_id,
                        plan_digest=plan.digest,
                        results=tuple(results),
                        resources=resources,
                    )
                )
        except BaseException as error:
            primary_error = error
            raise
        finally:
            if lease is not None and self._lease_port is not None:
                try:
                    self._lease_port.release(lease)
                except Exception as release_error:
                    if primary_error is None:
                        raise
                    primary_error.add_note(
                        "mutation lease release also failed: "
                        f"{type(release_error).__name__}: {release_error}"
                    )

        ended_at = self._clock()
        statuses = [result.status for result in results]
        summary_status = self._summary_status(statuses)
        summary = RunSummary(
            run_id=context.run_id,
            plan_digest=plan.digest,
            status=summary_status,
            passed=sum(status is ProbeStatus.PASS for status in statuses),
            failed=sum(status is ProbeStatus.FAIL for status in statuses),
            skipped=sum(
                status
                in {
                    ProbeStatus.SKIP,
                    ProbeStatus.NOT_RUN,
                    ProbeStatus.NOT_APPLICABLE,
                }
                for status in statuses
            ),
            started_at=started_at,
            ended_at=ended_at,
        )
        return LifecycleOutcome(summary=summary, results=tuple(results))

    def _resume_results(
        self,
        plan: CertificationPlan,
        context: ExecutionContext,
        *,
        snapshot: ResumeSnapshot | None = None,
    ) -> list[ProbeResult]:
        snapshot = snapshot or self._resume_store.load(context.run_id)
        if snapshot is None:
            return []
        if snapshot.plan_digest != plan.digest:
            raise ValueError("resume state belongs to a different certification plan")
        plan_ids = {probe.probe_id for probe in plan.probes}
        reusable = {ProbeStatus.PASS, ProbeStatus.NOT_APPLICABLE}
        if self._policy.reuse_degraded_results:
            reusable.add(ProbeStatus.DEGRADED)
        reusable_by_id = {
            result.probe_id: result
            for result in snapshot.results
            if result.probe_id in plan_ids
            and result.source_fingerprint == plan.digest
            and result.status in reusable
        }
        prefix: list[ProbeResult] = []
        for probe in plan.probes:
            result = reusable_by_id.get(probe.probe_id)
            if result is None:
                break
            prefix.append(result)
        return prefix

    def _blocked_by_dependency(
        self,
        dependencies: tuple[str, ...],
        results: dict[str, ProbeResult],
        probes: dict[str, ProbeDefinition],
        context: ExecutionContext,
    ) -> bool:
        for dependency in dependencies:
            result = results.get(dependency)
            definition = probes.get(dependency)
            if result is None or definition is None:
                return True
            if result.status is ProbeStatus.PASS:
                continue
            if result.status is ProbeStatus.DEGRADED and (
                not context.strict or definition.continue_on_degraded
            ):
                continue
            return True
        return False

    @staticmethod
    def _is_blocking_failure(
        result: ProbeResult,
        probe: ProbeDefinition,
        *,
        strict: bool,
    ) -> bool:
        if result.status is ProbeStatus.FAIL:
            return True
        return strict and result.status is ProbeStatus.DEGRADED and not probe.continue_on_degraded

    def _execute_safely(
        self,
        probe: ProbeDefinition,
        context: ExecutionContext,
    ) -> ProbeResult:
        try:
            result = self._executor.execute(probe, context)
            if result.probe_id != probe.probe_id:
                raise ValueError("executor returned a result for a different probe")
            if result.source_fingerprint != context.plan_digest:
                raise ValueError("executor result is not bound to the current plan")
            return result
        except Exception as exc:  # executor ports are an isolation boundary
            now = self._clock()
            summary = f"probe executor failed: {type(exc).__name__}"
            digest = hashlib.sha256(f"application:{probe.probe_id}:{summary}".encode()).hexdigest()
            return ProbeResult(
                probe_id=probe.probe_id,
                status=ProbeStatus.FAIL,
                summary=summary,
                started_at=now,
                ended_at=now,
                source_fingerprint=context.plan_digest,
                failure=FailureClassification(
                    failure_class=FailureClass.APPLICATION,
                    owner=probe.owner,
                    fingerprint=digest,
                    summary=summary,
                ),
            )

    def _fenced_result(
        self,
        result: ProbeResult,
        *,
        probe: ProbeDefinition,
        error: Exception,
    ) -> ProbeResult:
        """Invalidate an executor result produced after heartbeat failure."""

        lease_summary = f"mutation lease heartbeat failed: {type(error).__name__}"
        if result.status is ProbeStatus.FAIL and result.failure is not None:
            return result.model_copy(update={"summary": f"{result.summary}; {lease_summary}"})
        digest = hashlib.sha256(
            f"lease:{probe.probe_id}:{lease_summary}".encode()
        ).hexdigest()
        failure_class = (
            FailureClass.AUTHORIZATION
            if isinstance(error, StaleLeaseError)
            else FailureClass.TRANSIENT_NETWORK
        )
        return result.model_copy(
            update={
                "status": ProbeStatus.FAIL,
                "summary": lease_summary,
                "failure": FailureClassification(
                    failure_class=failure_class,
                    owner=probe.owner,
                    fingerprint=digest,
                    summary=lease_summary,
                ),
            }
        )

    @staticmethod
    def _summary_status(statuses: list[ProbeStatus]) -> ProbeStatus:
        if any(status is ProbeStatus.FAIL for status in statuses):
            return ProbeStatus.FAIL
        if any(status is ProbeStatus.DEGRADED for status in statuses):
            return ProbeStatus.DEGRADED
        return ProbeStatus.PASS
