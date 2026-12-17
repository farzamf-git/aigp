"""Canonical evidence, event registry, and completeness tests."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agentic_harness.shared.observability import (
    CANONICAL_EVENTS,
    CanonicalEventName,
    CanonicalEvidence,
    EvidenceGapKind,
    EvidenceRequirement,
    IdentityEvidence,
    InMemoryTelemetryRecorder,
    JourneyContext,
    canonical_event_definition,
    canonical_evidence,
    evaluate_completeness,
    evidence_attributes,
    evidence_scope,
    identity_evidence_scope,
    instrumentation,
    journey_scope,
)

_SOURCE = (
    Path(__file__).resolve().parents[3]
    / "blueprints"
    / "shared"
    / "observability"
    / "src"
    / "agentic_harness.shared.observability"
)


def _journey() -> JourneyContext:
    return JourneyContext(
        journey_id="jrn_test",
        application_ref="app-ref",
        phase="authorization",
    )


def _identity(**overrides: object) -> IdentityEvidence:
    return IdentityEvidence(
        **{
            "principal_ref": "principal-ref",
            "agent_ref": "agent-ref",
            "workload_ref": "workload-ref",
            "authority_ref": "authority-ref",
            "authority_version": 3,
            "decision_ref": "decision-ref",
            "release_ref": "release-ref",
            **overrides,
        }
    )


def test_canonical_evidence_uses_safe_task_local_scopes() -> None:
    with journey_scope(_journey()), identity_evidence_scope(_identity()):
        evidence = canonical_evidence(
            CanonicalEventName.AUTHORIZATION_ALLOWED,
            enforcement_point="gateway.target.invoke",
            decision_effect="allow",
            action="target.invoke",
            resource_ref="resource-ref",
        )

    fields = evidence.as_log_fields()
    assert fields["journey_id"] == "jrn_test"
    assert fields["principal_ref"] == "principal-ref"
    assert fields["decision_ref"] == "decision-ref"
    assert fields["enforcement_point"] == "gateway.target.invoke"
    assert fields["decision_effect"] == "allow"
    assert evidence.missing_required_fields() == frozenset()
    assert evidence.event_definition().name == "authorization.allowed"


def test_canonical_evidence_rejects_missing_required_fields() -> None:
    with pytest.raises(ValueError, match="decision_ref"):
        canonical_evidence(
            CanonicalEventName.AUTHORIZATION_DENIED,
            journey=_journey(),
            enforcement_point="gateway.target.invoke",
            decision_effect="deny",
        )

    incomplete = canonical_evidence(
        CanonicalEventName.AUTHORIZATION_DENIED,
        journey=_journey(),
        enforcement_point="gateway.target.invoke",
        decision_effect="deny",
        validate=False,
    )
    assert incomplete.missing_required_fields() == frozenset({"decision_ref"})


def test_extra_attributes_cannot_spoof_canonical_fields() -> None:
    with pytest.raises(ValueError, match="reserved"):
        CanonicalEvidence(
            event="routing.selected",
            journey=_journey(),
            attributes={"journey_id": "caller-controlled"},
        )
    with pytest.raises(ValueError, match="sensitive"):
        CanonicalEvidence(
            event="routing.selected",
            journey=_journey(),
            attributes={"api_key": "secret"},
        )


def test_evidence_attribute_helper_prefers_trusted_scope_values() -> None:
    with journey_scope(_journey()), identity_evidence_scope(_identity()):
        attributes = evidence_attributes(
            attributes={
                "agentic.journey.id": "spoofed",
                "agentic.identity.principal.ref": "spoofed",
                "routing.strategy": "semantic",
            }
        )

    assert attributes["agentic.journey.id"] == "jrn_test"
    assert attributes["agentic.identity.principal.ref"] == "principal-ref"
    assert attributes["routing.strategy"] == "semantic"


def test_evidence_scope_bridges_an_envelope_to_existing_instrumentation() -> None:
    evidence = canonical_evidence(
        CanonicalEventName.AUTHORIZATION_ALLOWED,
        journey=_journey(),
        identity=_identity(),
        enforcement_point="gateway.target.invoke",
        decision_effect="allow",
    )

    recorder = InMemoryTelemetryRecorder()
    obs = instrumentation("tests.evidence", recorder=recorder)

    with evidence_scope(evidence):
        obs.event(evidence.event_definition())

    attributes = recorder.by_kind("event")[0].attributes
    assert attributes["agentic.journey.id"] == "jrn_test"
    assert attributes["agentic.authorization.decision.ref"] == "decision-ref"


def test_canonical_evidence_adapts_to_shared_contract() -> None:
    evidence = canonical_evidence(
        CanonicalEventName.JOURNEY_COMPLETED,
        journey=_journey(),
        outcome="approved",
    )

    envelope = evidence.to_evidence_envelope(
        event_id="event_12345678",
        producer="agentic.observability",
    )

    assert envelope.event_type == "journey.completed"
    assert envelope.attribute("journey_id") == "jrn_test"
    assert envelope.attribute("outcome") == "approved"


def test_evidence_rejects_inconsistent_application_binding() -> None:
    with pytest.raises(ValueError, match="application_ref values must match"):
        CanonicalEvidence(
            event="journey.started",
            journey=_journey(),
            identity=_identity(application_ref="different-app"),
        )


def test_registry_declares_release_as_durable_authorization_evidence() -> None:
    definition = canonical_event_definition(CanonicalEventName.RESPONSE_RELEASE_ALLOWED)
    evidence = canonical_evidence(
        CanonicalEventName.RESPONSE_RELEASE_ALLOWED,
        journey=_journey(),
        identity=_identity(),
        decision_effect="allow",
    )

    assert definition.durable_audit_required is True
    assert definition.enforcement_point == "response.release"
    assert evidence.enforcement_point == "response.release"
    assert {"decision_ref", "release_ref", "enforcement_point"} <= definition.required_fields
    assert CANONICAL_EVENTS[definition.name.value] is definition


def test_completeness_reports_missing_fields_and_missing_events() -> None:
    started = canonical_evidence(CanonicalEventName.JOURNEY_STARTED, journey=_journey())
    incomplete_release = canonical_evidence(
        CanonicalEventName.RESPONSE_RELEASE_ALLOWED,
        journey=_journey(),
        identity=_identity(decision_ref=None),
        enforcement_point="response.release",
        decision_effect="allow",
        validate=False,
    )
    requirements = [
        EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_STARTED),
        EvidenceRequirement.canonical(CanonicalEventName.RESPONSE_RELEASE_ALLOWED),
        EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_COMPLETED),
    ]

    result = evaluate_completeness([started, incomplete_release], requirements)

    assert result.complete is False
    assert result.score == pytest.approx(1 / 3)
    assert [gap.kind for gap in result.gaps] == [
        EvidenceGapKind.MISSING_FIELDS,
        EvidenceGapKind.MISSING_EVENT,
    ]
    assert result.gaps[0].missing_fields == frozenset({"decision_ref"})
    assert result.gaps[1].missing_fields == frozenset({"outcome", "journey_id"})


def test_completeness_accepts_a_complete_lifecycle() -> None:
    evidence = [
        canonical_evidence(CanonicalEventName.JOURNEY_STARTED, journey=_journey()),
        canonical_evidence(
            CanonicalEventName.RESPONSE_RELEASE_ALLOWED,
            journey=_journey(),
            identity=_identity(),
            enforcement_point="response.release",
            decision_effect="allow",
        ),
        canonical_evidence(
            CanonicalEventName.JOURNEY_COMPLETED,
            journey=_journey(),
            outcome="approved",
        ),
    ]
    requirements = [
        EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_STARTED),
        EvidenceRequirement.canonical(CanonicalEventName.RESPONSE_RELEASE_ALLOWED),
        EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_COMPLETED),
    ]

    result = evaluate_completeness(evidence, requirements)

    assert result.complete is True
    assert result.score == 1.0
    assert result.gaps == ()


def test_completeness_never_combines_different_journeys_implicitly() -> None:
    evidence = [
        canonical_evidence(
            CanonicalEventName.JOURNEY_STARTED,
            journey=JourneyContext(journey_id="jrn_one"),
        ),
        canonical_evidence(
            CanonicalEventName.JOURNEY_COMPLETED,
            journey=JourneyContext(journey_id="jrn_two"),
            outcome="approved",
        ),
    ]

    with pytest.raises(ValueError, match="journey_id is required"):
        evaluate_completeness(
            evidence,
            [EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_STARTED)],
        )


def test_completeness_rejects_duplicate_requirement_ids() -> None:
    duplicate = EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_STARTED)

    with pytest.raises(ValueError, match="requirement_id values must be unique"):
        evaluate_completeness([], [duplicate, duplicate])


def test_observability_source_keeps_modular_dependency_boundary() -> None:
    forbidden_roots = {
        "agentic_harness.shared.identity",
        "app",
        "boto3",
        "botocore",
    }
    forbidden_prefixes = (
        "example_application",
        "opentelemetry.sdk",
        "opentelemetry.exporter",
    )
    imports: set[str] = set()
    for path in _SOURCE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)

    assert not {
        module
        for module in imports
        if module.split(".", 1)[0] in forbidden_roots or module.startswith(forbidden_prefixes)
    }
