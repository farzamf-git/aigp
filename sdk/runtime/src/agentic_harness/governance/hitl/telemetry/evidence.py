"""Privacy-safe evidence for durable human-review lifecycle transitions."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


class HitlEvidence:
    """Publish non-authoritative lifecycle facts without protected content."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.hitl",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def requested(
        self,
        *,
        source: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event("hitl.requested", attributes={"source": source}, references=references)

    def claimed(
        self,
        *,
        source: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event("hitl.claimed", attributes={"source": source}, references=references)

    def decided(
        self,
        *,
        source: str,
        outcome: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event(
            "hitl.decided",
            attributes={"source": source, "outcome": outcome.lower()},
            references=references,
        )

    def released(
        self,
        *,
        source: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event("hitl.released", attributes={"source": source}, references=references)

    def _event(
        self,
        event_type: str,
        *,
        attributes: dict[str, str],
        references: tuple[SafeReference, ...],
    ) -> EvidenceEnvelope:
        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"hitl-{uuid4().hex}",
            event_type=event_type,
            producer=self._producer,
            attributes=attributes,
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter review state.
                pass
        return envelope
