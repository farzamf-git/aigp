"""Privacy-safe delivery evidence adapters.

The CD state machine remains authoritative and provider-neutral.  This module
adapts its existing recorder protocol to the shared evidence contract using
only opaque references supplied by the application composition root.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from uuid import uuid4

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import (
    EvidenceEnvelope,
    ImmutableSchema,
    SafeReference,
    TelemetrySink,
)
from agentic_harness_delivery.cd.contracts.models import (
    EvidenceKind,
    GateEvidence,
    ObservationEvidence,
    PromotionEvidence,
    PromotionRequest,
    PromotionResult,
    StateTransition,
)
from agentic_harness_delivery.cd.integrations.ports import PromotionRecorder

_SAFE_CLASSIFICATION = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$")


class DeliveryEvidenceContext(ImmutableSchema):
    """Opaque join keys supplied by the delivery adoption layer.

    A workload may use a user, workload, pipeline, or delegated principal.
    CD never receives the source identifier used to create these references.
    """

    journey_ref: SafeReference
    release_ref: SafeReference
    promotion_ref: SafeReference
    actor_ref: SafeReference | None = None
    workload_ref: SafeReference | None = None
    application_ref: SafeReference | None = None
    adoption_ref: SafeReference | None = None

    @model_validator(mode="after")
    def _references_must_be_distinct(self) -> DeliveryEvidenceContext:
        unsafe_algorithms = {"identity", "none", "plain", "plaintext", "raw"}
        if any(reference.algorithm.lower() in unsafe_algorithms for reference in self.references):
            raise ValueError("delivery evidence references must not use a raw algorithm")
        values = tuple(reference.value for reference in self.references)
        if len(values) != len(set(values)):
            raise ValueError("delivery evidence references must be purpose-separated")
        return self

    @property
    def references(self) -> tuple[SafeReference, ...]:
        """Return all available references in a stable order."""

        return tuple(
            reference
            for reference in (
                self.journey_ref,
                self.release_ref,
                self.promotion_ref,
                self.actor_ref,
                self.workload_ref,
                self.application_ref,
                self.adoption_ref,
            )
            if reference is not None
        )


class DeliveryAdoptionStatus(ImmutableSchema):
    """Bounded adoption outcome suitable for release/promotion evidence."""

    profile: str = Field(min_length=1, max_length=256)
    capability_count: int = Field(ge=0)
    integration_count: int = Field(ge=0)
    ready: bool
    live_certified: bool = False


EvidenceContextProvider = Callable[[PromotionRequest], DeliveryEvidenceContext]


class EnvelopePromotionRecorder:
    """Mirror CD records to a generic telemetry sink without raw request data.

    The adapter deliberately ignores ``requested_by``, ``correlation_id``,
    summaries, artifact locations, exception messages, and arbitrary evidence
    attributes.  Identity-aware joins come exclusively from purpose-separated
    ``SafeReference`` values.
    """

    def __init__(
        self,
        *,
        sink: TelemetrySink,
        context_provider: EvidenceContextProvider,
        delegate: PromotionRecorder | None = None,
    ) -> None:
        self._sink = sink
        self._context_provider = context_provider
        self._delegate = delegate

    def record_evidence(
        self,
        request: PromotionRequest,
        evidence: PromotionEvidence,
    ) -> None:
        context = self._context_provider(request)
        try:
            self._sink.event(promotion_control_evidence(evidence, context=context))
        except Exception:  # noqa: BLE001 - telemetry is not promotion authority
            pass
        if self._delegate is not None:
            self._delegate.record_evidence(request, evidence)

    def record_transition(
        self,
        request: PromotionRequest,
        transition: StateTransition,
    ) -> None:
        context = self._context_provider(request)
        try:
            self._sink.event(promotion_transition_evidence(transition, context=context))
        except Exception:  # noqa: BLE001 - telemetry is not promotion authority
            pass
        if self._delegate is not None:
            self._delegate.record_transition(request, transition)


def promotion_control_evidence(
    evidence: PromotionEvidence,
    *,
    context: DeliveryEvidenceContext,
    event_id: str | None = None,
) -> EvidenceEnvelope:
    """Project one CD control outcome into bounded operational evidence."""

    attributes: dict[str, str | int | float | bool | None] = {
        "control_kind": evidence.kind.value,
        "outcome": evidence.outcome.value,
        "producer_class": _classification(evidence.produced_by),
    }
    if isinstance(evidence, GateEvidence):
        attributes.update(
            {
                "gate_name": _classification(evidence.gate_name),
                "gate_phase": evidence.phase.value,
            }
        )
    if isinstance(evidence, ObservationEvidence):
        attributes.update(
            {
                "failed_samples": evidence.failed_samples,
                "passed_samples": evidence.passed_samples,
                "sample_count": evidence.sample_count,
            }
        )
    return EvidenceEnvelope.from_mapping(
        event_id=event_id or f"cd-control-{uuid4()}",
        event_type=_event_type_for(evidence.kind),
        producer="agentic.cd",
        references=context.references,
        attributes=attributes,
        occurred_at=evidence.observed_at,
    )


def promotion_transition_evidence(
    transition: StateTransition,
    *,
    context: DeliveryEvidenceContext,
    event_id: str | None = None,
) -> EvidenceEnvelope:
    """Project one validated state transition without raw promotion IDs."""

    return EvidenceEnvelope.from_mapping(
        event_id=event_id or f"cd-transition-{uuid4()}",
        event_type="delivery.cd.promotion-transition",
        producer="agentic.cd",
        references=context.references,
        attributes={
            "evidence_count": len(transition.evidence_ids),
            "previous_state": (
                transition.previous_state.value if transition.previous_state is not None else "none"
            ),
            "sequence": transition.sequence,
            "state": transition.state.value,
        },
        occurred_at=transition.occurred_at,
    )


def promotion_result_evidence(
    result: PromotionResult,
    *,
    context: DeliveryEvidenceContext,
    event_id: str | None = None,
    occurred_at: datetime | None = None,
) -> EvidenceEnvelope:
    """Project the terminal result for release-to-environment correlation."""

    if not result.terminal:
        raise ValueError("promotion result evidence requires a terminal result")
    resolved_occurred_at = occurred_at
    if resolved_occurred_at is None and result.transitions:
        resolved_occurred_at = result.transitions[-1].occurred_at
    return EvidenceEnvelope.from_mapping(
        event_id=event_id or f"cd-result-{uuid4()}",
        event_type="delivery.cd.promotion-result",
        producer="agentic.cd",
        references=context.references,
        attributes={
            "evidence_count": len(result.evidence),
            "outcome": "succeeded" if result.succeeded else "not_succeeded",
            "policy_ref": _classification(result.policy_ref),
            "state": result.state.value,
            "terminal": result.terminal,
            "transition_count": len(result.transitions),
        },
        occurred_at=resolved_occurred_at,
    )


def delivery_adoption_evidence(
    adoption: DeliveryAdoptionStatus,
    *,
    context: DeliveryEvidenceContext,
    event_id: str | None = None,
    occurred_at: datetime | None = None,
) -> EvidenceEnvelope:
    """Project full-profile adoption without embedding the adoption manifest."""

    return EvidenceEnvelope.from_mapping(
        event_id=event_id or f"cd-adoption-{uuid4()}",
        event_type="delivery.cd.adoption",
        producer="agentic.cd",
        references=context.references,
        attributes={
            "capability_count": adoption.capability_count,
            "integration_count": adoption.integration_count,
            "live_certified": adoption.live_certified,
            "profile": _classification(adoption.profile),
            "ready": adoption.ready,
        },
        occurred_at=occurred_at,
    )


def _event_type_for(kind: EvidenceKind) -> str:
    if kind is EvidenceKind.RELEASE_VERIFICATION:
        return "delivery.cd.release-verification"
    if kind in {EvidenceKind.PROMOTION, EvidenceKind.FINALIZATION}:
        return "delivery.cd.promotion-control"
    return "delivery.cd.control"


def _classification(value: str) -> str:
    return value if _SAFE_CLASSIFICATION.fullmatch(value) else "unclassified"


__all__ = [
    "DeliveryAdoptionStatus",
    "DeliveryEvidenceContext",
    "EnvelopePromotionRecorder",
    "delivery_adoption_evidence",
    "promotion_control_evidence",
    "promotion_result_evidence",
    "promotion_transition_evidence",
]
