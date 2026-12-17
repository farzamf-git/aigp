"""Provider-neutral health and lifecycle evidence."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


class HealthEvidence:
    """Publish health facts without component IDs as metric-like attributes."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.health",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def signal(
        self,
        *,
        component_type: str,
        application: str,
        environment: str,
        region: str,
        facet: str,
        status: str,
        source: str,
        reason_code: str,
        lifecycle: bool,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        """Record one bounded signal; identity belongs in opaque references."""

        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"health-{uuid4().hex}",
            event_type="health.lifecycle.signal" if lifecycle else "health.signal",
            producer=self._producer,
            attributes={
                "component_type": component_type,
                "application": application,
                "environment": environment,
                "region": region,
                "facet": facet,
                "status": status,
                "source": source,
                "reason_code": reason_code,
            },
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter health state.
                pass
        return envelope
