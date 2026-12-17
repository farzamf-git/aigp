"""Focused CD tests for privacy-safe identity-aware delivery evidence."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference
from agentic_harness_delivery.cd import (
    DeliveryAdoptionStatus,
    DeliveryEvidenceContext,
    EnvelopePromotionRecorder,
    EvidenceKind,
    EvidenceOutcome,
    PromotionResult,
    PromotionState,
    StateTransition,
    delivery_adoption_evidence,
    promotion_control_evidence,
    promotion_result_evidence,
    promotion_transition_evidence,
)
from tests.unit.agentic_cd.conftest import (
    NOW,
    make_evidence,
    make_policy,
    make_request,
)

ROOT = Path(__file__).parents[3]
CD_SOURCE = ROOT / "blueprints" / "delivery" / "cd" / "src" / "agentic_harness_delivery.cd"


def _reference(*, purpose: str, kind: str, suffix: str) -> SafeReference:
    return SafeReference(
        value=f"hmac-sha256:{suffix * 32}",
        kind=kind,
        purpose=purpose,
        algorithm="hmac-sha256",
        key_version="2026-09",
        purpose_version="v1",
        environment="test",
        security_domain="delivery",
    )


def _context() -> DeliveryEvidenceContext:
    return DeliveryEvidenceContext(
        journey_ref=_reference(purpose="observability.journey", kind="journey", suffix="a"),
        release_ref=_reference(purpose="delivery.release", kind="release", suffix="b"),
        promotion_ref=_reference(purpose="delivery.promotion", kind="promotion", suffix="c"),
        actor_ref=_reference(purpose="identity.principal", kind="principal", suffix="d"),
        workload_ref=_reference(purpose="identity.workload", kind="workload", suffix="e"),
        application_ref=_reference(
            purpose="identity.application",
            kind="application",
            suffix="f",
        ),
        adoption_ref=_reference(purpose="delivery.adoption", kind="adoption", suffix="0"),
    )


@dataclass
class Sink:
    events: list[EvidenceEnvelope] = field(default_factory=list)

    def event(self, evidence: EvidenceEnvelope) -> None:
        self.events.append(evidence)


class FailingSink:
    def event(self, evidence: EvidenceEnvelope) -> None:
        raise RuntimeError("provider-specific telemetry fault")


@dataclass
class Delegate:
    evidence: list[object] = field(default_factory=list)
    transitions: list[object] = field(default_factory=list)

    def record_evidence(self, request, evidence) -> None:
        self.evidence.append(evidence)

    def record_transition(self, request, transition) -> None:
        self.transitions.append(transition)


def _transition() -> StateTransition:
    return StateTransition(
        sequence=1,
        previous_state=PromotionState.REQUESTED,
        state=PromotionState.RELEASE_VERIFIED,
        reason="release verified",
        occurred_at=NOW,
        evidence_ids=("raw-evidence-id",),
    )


def test_cd_evidence_omits_raw_identity_request_and_provider_values() -> None:
    request = make_request()
    control = make_evidence(
        EvidenceKind.RELEASE_VERIFICATION,
        outcome=EvidenceOutcome.PASSED,
        summary="message containing secret-token-value",
    )
    control_values = control.model_dump()
    control_values["attributes"] = {
        "authorization": "Bearer secret-token-value",
        "provider_response": "private",
    }
    control = type(control).model_validate(control_values)

    envelope = promotion_control_evidence(
        control,
        context=_context(),
        event_id="cd-release-evidence-1",
    )
    rendered = envelope.model_dump_json()

    assert envelope.event_type == "delivery.cd.release-verification"
    assert request.requested_by not in rendered
    assert request.correlation_id not in rendered
    assert request.release.signature_ref not in rendered
    assert "secret-token-value" not in rendered
    assert "provider_response" not in rendered
    assert envelope.references == _context().references


def test_recorder_mirrors_safe_envelopes_and_preserves_existing_delegate() -> None:
    sink = Sink()
    delegate = Delegate()
    recorder = EnvelopePromotionRecorder(
        sink=sink,
        context_provider=lambda _request: _context(),
        delegate=delegate,
    )
    request = make_request()
    evidence = make_evidence(EvidenceKind.PROMOTION)
    transition = _transition()

    recorder.record_evidence(request, evidence)
    recorder.record_transition(request, transition)

    assert [event.event_type for event in sink.events] == [
        "delivery.cd.promotion-control",
        "delivery.cd.promotion-transition",
    ]
    assert delegate.evidence == [evidence]
    assert delegate.transitions == [transition]
    assert "raw-evidence-id" not in sink.events[1].model_dump_json()


def test_telemetry_failure_does_not_skip_authoritative_delegate() -> None:
    delegate = Delegate()
    recorder = EnvelopePromotionRecorder(
        sink=FailingSink(),
        context_provider=lambda _request: _context(),
        delegate=delegate,
    )
    evidence = make_evidence(EvidenceKind.PROMOTION)
    transition = _transition()

    recorder.record_evidence(make_request(), evidence)
    recorder.record_transition(make_request(), transition)

    assert delegate.evidence == [evidence]
    assert delegate.transitions == [transition]


def test_terminal_promotion_and_adoption_evidence_are_bounded() -> None:
    request = make_request()
    transition = _transition()
    result = PromotionResult(
        request=request,
        policy_ref=make_policy().ref,
        state=PromotionState.SUCCEEDED,
        evidence=(make_evidence(EvidenceKind.FINALIZATION),),
        transitions=(transition,),
    )
    promotion = promotion_result_evidence(
        result,
        context=_context(),
        event_id="cd-result-evidence-1",
        occurred_at=NOW,
    )
    adoption = delivery_adoption_evidence(
        DeliveryAdoptionStatus(
            profile="complete",
            capability_count=24,
            integration_count=18,
            ready=True,
            live_certified=True,
        ),
        context=_context(),
        event_id="cd-adoption-evidence-1",
        occurred_at=NOW,
    )
    transition_evidence = promotion_transition_evidence(
        transition,
        context=_context(),
        event_id="cd-transition-evidence-1",
    )

    assert promotion.attribute("state") == "succeeded"
    assert adoption.attribute("ready") is True
    assert transition_evidence.attribute("evidence_count") == 1
    rendered = promotion.model_dump_json() + adoption.model_dump_json()
    assert request.promotion_id not in rendered
    assert request.release.release_id not in rendered


def test_delivery_context_requires_purpose_separated_reference_values() -> None:
    same = _reference(purpose="delivery.release", kind="release", suffix="a")
    with pytest.raises(ValidationError, match="purpose-separated"):
        DeliveryEvidenceContext(
            journey_ref=same,
            release_ref=same.model_copy(update={"purpose": "delivery.release"}),
            promotion_ref=_reference(
                purpose="delivery.promotion",
                kind="promotion",
                suffix="b",
            ),
        )

    raw = same.model_copy(update={"algorithm": "raw"})
    with pytest.raises(ValidationError, match="raw algorithm"):
        DeliveryEvidenceContext(
            journey_ref=raw,
            release_ref=_reference(
                purpose="delivery.release",
                kind="release",
                suffix="b",
            ),
            promotion_ref=_reference(
                purpose="delivery.promotion",
                kind="promotion",
                suffix="c",
            ),
        )


def test_cd_source_keeps_identity_observability_and_workload_outside() -> None:
    forbidden_roots = {
        "agentic",
        "agentic_harness",
        "agentic_harness.shared.identity",
        "agentic_harness.shared.observability",
        "app",
        "configs",
        "deploy",
    }
    imports: set[str] = set()
    for source in CD_SOURCE.glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module.split(".", 1)[0])
    assert imports.isdisjoint(forbidden_roots)
