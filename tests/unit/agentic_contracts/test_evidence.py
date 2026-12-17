"""Focused tests for framework-neutral evidence contracts."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentic_harness.shared.contracts import (
    EVIDENCE_SCHEMA_VERSION,
    AuditSink,
    EvidenceAttribute,
    EvidenceEnvelope,
    IntegrationStatus,
    ReferenceFactory,
    SafeReference,
    SchemaVersion,
    TelemetrySink,
    require_compatible_version,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
EVIDENCE_MODULE = (
    REPOSITORY_ROOT
    / "sdk"
    / "runtime"
    / "src"
    / "agentic_harness"
    / "shared"
    / "contracts"
    / "evidence"
    / "models.py"
)


def _reference(
    *,
    purpose: str = "telemetry/principal",
    kind: str = "principal",
) -> SafeReference:
    return SafeReference(
        value="ref_4f9c6640d9034f32",
        kind=kind,
        purpose=purpose,
        algorithm="hmac-sha256",
        key_version="2026-09",
        purpose_version="v1",
        environment="test",
        security_domain="example",
    )


def _envelope() -> EvidenceEnvelope:
    return EvidenceEnvelope.from_mapping(
        event_id="evt_01a0c76cd0537c27",
        event_type="authorization.decision",
        producer="example.gateway",
        occurred_at=datetime(2026, 9, 21, tzinfo=UTC),
        references=(_reference(),),
        attributes={
            "decision_effect": "allow",
            "retry_count": 0,
            "policy_matched": True,
            "candidate_refs": ("target_a", "target_b"),
        },
    )


def test_safe_reference_and_evidence_envelope_are_deeply_immutable() -> None:
    envelope = _envelope()

    with pytest.raises(ValidationError, match="frozen"):
        envelope.event_type = "changed"  # type: ignore[misc]
    with pytest.raises(ValidationError, match="frozen"):
        envelope.references[0].value = "changed-value"  # type: ignore[misc]
    with pytest.raises(TypeError):
        envelope.attributes[0] = EvidenceAttribute(name="other", value="value")  # type: ignore[index]

    assert envelope.schema_version == EVIDENCE_SCHEMA_VERSION
    assert envelope.attribute("decision_effect") == "allow"
    assert envelope.attribute("missing") is None
    assert [attribute.name for attribute in envelope.attributes] == sorted(
        attribute.name for attribute in envelope.attributes
    )


def test_evidence_envelope_rejects_unsafe_shapes_and_ambiguous_entries() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        EvidenceEnvelope(
            event_id="evt_01a0c76cd0537c27",
            event_type="authorization.decision",
            producer="example.gateway",
            occurred_at=datetime(2026, 9, 21),
        )

    with pytest.raises(ValidationError):
        EvidenceAttribute(name="request_payload", value={"secret": "value"})

    duplicate_attribute = EvidenceAttribute(name="decision_effect", value="allow")
    with pytest.raises(ValidationError, match="attribute names must be unique"):
        EvidenceEnvelope(
            event_id="evt_01a0c76cd0537c27",
            event_type="authorization.decision",
            producer="example.gateway",
            attributes=(duplicate_attribute, duplicate_attribute),
        )

    duplicate_reference = _reference()
    with pytest.raises(ValidationError, match="exact duplicates"):
        EvidenceEnvelope(
            event_id="evt_01a0c76cd0537c27",
            event_type="authorization.decision",
            producer="example.gateway",
            references=(duplicate_reference, duplicate_reference),
        )


def test_evidence_envelope_allows_multiple_references_of_the_same_kind() -> None:
    first = _reference(purpose="routing/candidate", kind="target")
    second = first.model_copy(update={"value": "ref_a9ad40c91da04aaa"})

    envelope = EvidenceEnvelope(
        event_id="evt_01a0c76cd0537c27",
        event_type="routing.candidates",
        producer="example.routing",
        references=(first, second),
    )

    assert envelope.references == (first, second)


def test_schema_version_compatibility_is_major_strict_and_minor_forward_safe() -> None:
    consumer = SchemaVersion(name="agentic.evidence", major=1, minor=2)
    older_producer = SchemaVersion(name="agentic.evidence", major=1, minor=1)
    newer_producer = SchemaVersion(name="agentic.evidence", major=1, minor=3)
    next_major = SchemaVersion(name="agentic.evidence", major=2, minor=0)

    assert consumer.ref == "agentic.evidence@v1.2"
    assert consumer.can_read(older_producer) is True
    require_compatible_version(older_producer, supported=consumer)

    with pytest.raises(ValueError, match="incompatible schema version"):
        require_compatible_version(newer_producer, supported=consumer)
    with pytest.raises(ValueError, match="incompatible schema version"):
        require_compatible_version(next_major, supported=consumer)


class _Factory:
    def reference(self, *, purpose: str, kind: str, value: str) -> SafeReference:
        return SafeReference(
            value=f"opaque_{len(purpose)}_{len(kind)}_{len(value)}",
            purpose=purpose,
            kind=kind,
            environment="test",
            security_domain="example",
        )


class _Telemetry:
    def __init__(self) -> None:
        self.events: list[EvidenceEnvelope] = []

    def event(self, evidence: EvidenceEnvelope) -> None:
        self.events.append(evidence)


class _Audit:
    def __init__(self) -> None:
        self.events: list[EvidenceEnvelope] = []

    def append(self, evidence: EvidenceEnvelope) -> None:
        self.events.append(evidence)


def test_protocols_are_structural_and_runtime_checkable() -> None:
    factory = _Factory()
    telemetry = _Telemetry()
    audit = _Audit()
    evidence = _envelope()

    assert isinstance(factory, ReferenceFactory)
    assert isinstance(telemetry, TelemetrySink)
    assert isinstance(audit, AuditSink)

    generated = factory.reference(
        purpose="audit/principal",
        kind="principal",
        value="sensitive-source-value",
    )
    telemetry.event(evidence)
    audit.append(evidence)

    assert generated.value != "sensitive-source-value"
    assert telemetry.events == [evidence]
    assert audit.events == [evidence]


def test_integration_status_enforces_monotonic_adoption_and_live_requirements() -> None:
    local = IntegrationStatus(
        integration="identity-observability",
        installed=True,
        configured=True,
        wired=True,
        tested=True,
        adapter="example.identity-observability:v1",
    )
    production = IntegrationStatus(
        integration="identity-observability",
        installed=True,
        configured=True,
        wired=True,
        tested=True,
        live_certified=True,
        live_certification_required=True,
        adapter="example.identity-observability:v1",
    )
    optional = IntegrationStatus(integration="optional-exporter", required=False)

    assert local.complete is True
    assert production.complete is True
    assert optional.complete is True

    with pytest.raises(ValidationError, match="wired requires"):
        IntegrationStatus(
            integration="broken",
            installed=True,
            wired=True,
            adapter="example.broken:v1",
        )
    with pytest.raises(ValidationError, match="adapter reference"):
        IntegrationStatus(
            integration="broken",
            installed=True,
            configured=True,
            wired=True,
        )

    uncertified = production.model_copy(update={"live_certified": False})
    assert uncertified.complete is False


def test_integration_status_supports_composition_registry_evidence() -> None:
    status = IntegrationStatus(
        integration="identity-observability",
        consumer="observability",
        provider="identity",
        installed=True,
        configured=True,
        wired=True,
        adapter="identity:observability/identity-observability",
    )

    assert status.key == ("identity-observability", "observability", "identity")
    assert status.registered is True
    assert status.manifest()["registered"] is True

    with pytest.raises(ValidationError, match="supplied together"):
        IntegrationStatus(
            integration="identity-observability",
            consumer="observability",
        )


def test_evidence_module_has_no_framework_or_application_imports() -> None:
    tree = ast.parse(EVIDENCE_MODULE.read_text(encoding="utf-8"))
    import_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            import_roots.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            import_roots.add(node.module.partition(".")[0])

    forbidden = {
        "agentic_harness.shared.identity",
        "agentic_harness.shared.observability",
        "app",
        "aws_xray_sdk",
        "boto3",
        "botocore",
        "opentelemetry",
    }
    assert not import_roots.intersection(forbidden)
