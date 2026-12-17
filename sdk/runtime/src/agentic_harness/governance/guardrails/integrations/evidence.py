"""Provider-neutral, payload-free guardrail decision evidence."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


class GuardrailEvidence:
    """Publish guardrail facts after enforcement has completed."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.guardrails",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def intervention(
        self,
        *,
        guardrail: str,
        plane: str,
        stage: str,
        reason_code: str,
        finding_count: int = 0,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        """Record an intervention without content, findings, credentials, or PII."""

        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"guardrail-{uuid4().hex}",
            event_type="guardrail.intervention",
            producer=self._producer,
            attributes={
                "guardrail": guardrail,
                "plane": plane,
                "stage": stage,
                "reason_code": reason_code,
                "finding_count": finding_count,
            },
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter enforcement.
                pass
        return envelope

    def evaluated(
        self,
        *,
        guardrail: str,
        plane: str,
        stage: str,
        action: str,
        reason_code: str | None = None,
        finding_count: int = 0,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        """Record a bounded decision without prompts, responses, or matches."""

        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"guardrail-{uuid4().hex}",
            event_type="guardrail.evaluated",
            producer=self._producer,
            attributes={
                "guardrail": guardrail,
                "plane": plane,
                "stage": stage,
                "action": action,
                "reason_code": reason_code,
                "finding_count": finding_count,
            },
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter enforcement.
                pass
        return envelope
