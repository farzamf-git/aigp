"""Provider-neutral FinOps decision and usage evidence service."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


class FinOpsEvidence:
    """Publish bounded financial-governance facts after source decisions."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.finops",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def budget_decision(
        self,
        *,
        action: str,
        allowed: bool,
        enforced: bool,
        reason_code: str,
        pricing_status: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event(
            "finops.budget.decision",
            attributes={
                "action": action,
                "allowed": allowed,
                "enforced": enforced,
                "reason_code": reason_code,
                "pricing_status": pricing_status,
            },
            references=references,
        )

    def usage(
        self,
        *,
        kind: str,
        service: str,
        operation: str,
        outcome: str,
        pricing_status: str,
        currency: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        return self._event(
            "finops.usage.recorded",
            attributes={
                "kind": kind,
                "service": service,
                "operation": operation,
                "outcome": outcome,
                "pricing_status": pricing_status,
                "currency": currency,
            },
            references=references,
        )

    def _event(
        self,
        event_type: str,
        *,
        attributes: dict[str, str | bool],
        references: tuple[SafeReference, ...],
    ) -> EvidenceEnvelope:
        envelope = EvidenceEnvelope.from_mapping(
            event_id=f"finops-{uuid4().hex}",
            event_type=event_type,
            producer=self._producer,
            attributes=attributes,
            references=references,
        )
        if self._sink is not None:
            try:
                self._sink.event(envelope)
            except Exception:  # noqa: BLE001 - telemetry cannot alter budget controls.
                pass
        return envelope
