"""Provider-neutral, privacy-safe evidence for policy decisions."""

from __future__ import annotations

from uuid import uuid4

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference, TelemetrySink


class PolicyEvidence:
    """Publish bounded authorization evidence without influencing decisions."""

    def __init__(
        self,
        sink: TelemetrySink | None = None,
        *,
        producer: str = "agentic.policies",
    ) -> None:
        self._sink = sink
        self._producer = producer

    def authorization_decision(
        self,
        *,
        policy: str,
        action: str,
        allowed: bool,
        reason: str,
        references: tuple[SafeReference, ...] = (),
    ) -> tuple[EvidenceEnvelope, EvidenceEnvelope]:
        """Record evaluated plus allowed/denied events using safe references."""

        attributes = {
            "policy": policy,
            "action": action,
            "outcome": "allowed" if allowed else "denied",
            "reason_code": reason.split(":", 1)[0],
        }
        evaluated = self._envelope(
            "authorization.evaluated",
            attributes=attributes,
            references=references,
        )
        outcome = self._envelope(
            "authorization.allowed" if allowed else "authorization.denied",
            attributes=attributes,
            references=references,
        )
        self._publish(evaluated)
        self._publish(outcome)
        return evaluated, outcome

    def _envelope(
        self,
        event_type: str,
        *,
        attributes: dict[str, str | bool],
        references: tuple[SafeReference, ...],
    ) -> EvidenceEnvelope:
        return EvidenceEnvelope.from_mapping(
            event_id=f"policy-{uuid4().hex}",
            event_type=event_type,
            producer=self._producer,
            attributes=attributes,
            references=references,
        )

    def _publish(self, envelope: EvidenceEnvelope) -> None:
        if self._sink is None:
            return
        try:
            self._sink.event(envelope)
        except Exception:  # noqa: BLE001 - telemetry cannot alter authorization.
            return
