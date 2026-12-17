"""Content-free context compilation evidence."""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from uuid import uuid4

from agentic_harness.shared.context.contracts import ContextCompilationEvidence
from agentic_harness.shared.contracts import EvidenceEnvelope, TelemetrySink


@runtime_checkable
class ContextEvidenceHook(Protocol):
    """Receive bounded compiler evidence without context content."""

    def record(self, evidence: ContextCompilationEvidence) -> EvidenceEnvelope | None:
        """Record one compiler decision."""

        ...


class ContextLifecycleEvidence:
    """Project compiler evidence into the shared telemetry envelope."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.context",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def record(self, evidence: ContextCompilationEvidence) -> EvidenceEnvelope:
        """Build and best-effort publish a content-free event."""

        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"context-{uuid4().hex}",
            event_type="context.compilation.completed",
            producer=self._producer,
            attributes={
                "plan_id": evidence.plan_id,
                "plan_version": evidence.plan_version,
                "profile": evidence.profile,
                "destination": evidence.destination,
                "outcome": evidence.outcome,
                "input_fragments": evidence.input_fragments,
                "output_fragments": evidence.output_fragments,
                "dropped_fragments": evidence.dropped_fragments,
                "transformed_fragments": evidence.transformed_fragments,
                "output_bytes": evidence.output_bytes,
                "output_tokens": evidence.output_tokens,
                "tactic_count": len(evidence.tactic_names),
                "reason_code": evidence.reason_code,
            },
            references=evidence.references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - evidence must not alter compilation.
                pass
        return envelope


__all__ = ["ContextEvidenceHook", "ContextLifecycleEvidence"]
