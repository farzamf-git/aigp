"""Content-free telemetry projection for context-source acquisition."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.context.sources.contracts import ContextSourceEvidence
from agentic_harness.shared.contracts import EvidenceEnvelope, TelemetrySink


class ContextSourceLifecycleEvidence:
    """Project source evidence into the shared telemetry envelope."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.context.sources",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def record(self, evidence: ContextSourceEvidence) -> EvidenceEnvelope:
        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"context-source-{uuid4().hex}",
            event_type="context.source.completed",
            producer=self._producer,
            attributes={
                "query_id": evidence.query_id,
                "source_id": evidence.source_id,
                "source_version": evidence.source_version,
                "provider": evidence.provider.value,
                "profile": evidence.profile.value,
                "purpose": evidence.purpose,
                "destination": evidence.destination,
                "operation": evidence.operation,
                "outcome": evidence.outcome,
                "result_count": evidence.result_count,
                "cache_hit": evidence.cache_hit,
                "latency_ms": evidence.latency_ms,
                "reason_code": evidence.reason_code,
            },
            references=evidence.references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - evidence cannot alter source release.
                pass
        return envelope


__all__ = ["ContextSourceLifecycleEvidence"]
