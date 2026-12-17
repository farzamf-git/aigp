"""Side-effect-free AgentCore Runtime health responder."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from threading import Event, Lock, Thread, current_thread
from typing import Any

from agentic_harness.governance.health.contracts.models import (
    ComponentRef,
    HealthFacet,
    HealthProducerKind,
    HealthSignal,
    HealthStatus,
    RuntimeComputeType,
    RuntimeHealthResponse,
    RuntimePlatformVersion,
)


class RuntimeHealthResponder:
    """Evaluate bounded local readiness checks before business dispatch."""

    def __init__(
        self,
        component: ComponentRef,
        *,
        service=None,
        readiness_checks: tuple[tuple[str, Any], ...] = (),
        build_provider=None,
        ttl_seconds: int = 180,
        clock=None,
        platform_version: RuntimePlatformVersion = RuntimePlatformVersion.V1,
        compute_type: RuntimeComputeType = RuntimeComputeType.MICROVM,
        capacity_provider_ref: str | None = None,
        busy_provider=None,
    ) -> None:
        self._component = component
        self._service = service
        self._checks = readiness_checks
        self._build_provider = build_provider or (lambda: {})
        self._ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self._platform_version = platform_version
        self._compute_type = compute_type
        self._capacity_provider_ref = capacity_provider_ref
        self._busy_provider = busy_provider or (lambda: False)

    def __call__(self, _context: Any = None) -> dict[str, Any]:
        now = self._clock()
        reasons: list[str] = []
        ready = True
        for name, check in self._checks:
            try:
                result = check()
                ok, reason = result if isinstance(result, tuple) else (bool(result), name)
            except Exception:
                ok, reason = False, f"{name}-check-failed"
            if not ok:
                ready = False
                reasons.append(str(reason).upper().replace(" ", "_")[:128])

        busy = False
        if ready:
            try:
                busy = bool(self._busy_provider())
            except Exception:
                busy = False
        status = (
            HealthStatus.BUSY
            if ready and busy
            else HealthStatus.HEALTHY
            if ready
            else HealthStatus.UNHEALTHY
        )
        if self._service is not None:
            expiry = now + timedelta(seconds=self._ttl_seconds)
            try:
                self._service.publish(
                    HealthSignal(
                        component=self._component,
                        facet=HealthFacet.LIVENESS,
                        status=HealthStatus.HEALTHY,
                        producer_kind=HealthProducerKind.RUNTIME_SELF,
                        source="runtime-self",
                        observed_at=now,
                        expires_at=expiry,
                    )
                )
                self._service.publish(
                    HealthSignal(
                        component=self._component,
                        facet=HealthFacet.READINESS,
                        status=status,
                        producer_kind=HealthProducerKind.RUNTIME_SELF,
                        source="runtime-self",
                        observed_at=now,
                        expires_at=expiry,
                        reason_code=reasons[0] if reasons else "OK",
                    )
                )
            except Exception:
                # Persistence and telemetry are evidence sinks, not prerequisites
                # for answering the bounded local health contract.
                pass
        response = RuntimeHealthResponse(
            component_id=self._component.component_id,
            component_type=self._component.kind,
            status=status,
            alive=True,
            ready=ready,
            version=self._component.version,
            observed_at=now,
            reason_codes=tuple(reasons),
            build=dict(self._build_provider() or {}),
            platform_version=self._platform_version,
            compute_type=self._compute_type,
            capacity_provider_ref=self._capacity_provider_ref,
            # AgentCore's native /ping contract has only Healthy and
            # HealthyBusy values. Application readiness is represented by this
            # reserved response's ``ready`` field; a failed native health check
            # is an HTTP error rather than a synthetic "Unhealthy" status.
            native_ping_status=("HealthyBusy" if busy else "Healthy"),
        )
        return response.model_dump(mode="json")


class RuntimeHeartbeat:
    """Publish runtime health on a bounded background cadence.

    The heartbeat owns only process-local scheduling. The injected responder
    owns readiness checks, persistence, telemetry, component identity, and
    expiry. A daemon thread avoids delaying Runtime startup on an evidence sink,
    while ``stop`` gives hosts a bounded graceful-shutdown hook.
    """

    def __init__(
        self,
        responder,
        *,
        interval_seconds: int = 60,
        error_hook=None,
        thread_name: str = "agentic-health-heartbeat",
    ) -> None:
        if interval_seconds < 1:
            raise ValueError("heartbeat interval must be at least one second")
        self._responder = responder
        self._interval_seconds = interval_seconds
        self._error_hook = error_hook or (lambda _exc: None)
        self._thread_name = thread_name
        self._stop = Event()
        self._lock = Lock()
        self._thread: Thread | None = None

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def publish_once(self) -> None:
        """Publish one heartbeat without exposing scheduler internals."""

        try:
            self._responder()
        except Exception as exc:
            try:
                self._error_hook(exc)
            except Exception:
                return

    def start(self) -> None:
        """Start one idempotent daemon publisher with an immediate first beat."""

        with self._lock:
            if self.running:
                return
            self._stop.clear()
            self._thread = Thread(
                target=self._run,
                name=self._thread_name,
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout_seconds: float = 5.0) -> None:
        """Request shutdown and wait for at most ``timeout_seconds``."""

        if timeout_seconds < 0:
            raise ValueError("heartbeat shutdown timeout cannot be negative")
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not current_thread():
            thread.join(timeout=timeout_seconds)
        with self._lock:
            if self._thread is thread and (thread is None or not thread.is_alive()):
                self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            self.publish_once()
            if self._stop.wait(self._interval_seconds):
                return
