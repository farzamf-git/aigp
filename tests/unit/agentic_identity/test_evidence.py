"""Privacy-safe Identity evidence and independent audit behavior."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference
from agentic_harness.shared.identity import (
    AgentIdentity,
    AuthorizationRequest,
    DecisionEffect,
    IdentityContext,
    IdentityEvidenceProvider,
    IdentityEvidencePublisher,
    IdentityService,
    JobIdentity,
    PrincipalIdentity,
    PrincipalType,
    StaticAuthorizer,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.config import EnforcementMode
from agentic_harness.shared.identity.errors import AuditWriteError

_SOURCE = (
    Path(__file__).resolve().parents[3]
    / "blueprints"
    / "shared"
    / "identity"
    / "src"
    / "agentic_harness.shared.identity"
)


class ReferenceFactory:
    def reference(self, *, purpose: str, kind: str, value: str) -> SafeReference:
        digest = hashlib.sha256(f"test-key:{purpose}:{value}".encode()).hexdigest()
        return SafeReference(
            value=f"ref_{digest}",
            kind=kind,
            purpose=purpose,
            algorithm="hmac-sha256",
            key_version="test-v1",
            purpose_version="v1",
            environment="test",
            security_domain="tests",
        )


class CaptureAudit:
    def __init__(self) -> None:
        self.events = []

    def write(self, event) -> None:
        self.events.append(event)


class BrokenAudit:
    def write(self, event) -> None:
        del event
        raise RuntimeError("durable audit unavailable")


class CaptureTelemetry:
    def __init__(self, *, broken: bool = False) -> None:
        self.events: list[EvidenceEnvelope] = []
        self.broken = broken

    def event(self, evidence: EvidenceEnvelope) -> None:
        if self.broken:
            raise RuntimeError("telemetry unavailable")
        self.events.append(evidence)


class CaptureEvidenceAudit:
    def __init__(self) -> None:
        self.events: list[EvidenceEnvelope] = []

    def append(self, evidence: EvidenceEnvelope) -> None:
        self.events.append(evidence)


class CaptureMetrics:
    def __init__(self) -> None:
        self.names: list[str] = []

    def emit(self, name, value=1, *, dimensions=None) -> None:
        del value, dimensions
        self.names.append(name)


def _identity() -> IdentityContext:
    return IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="principal-secret-123",
            security_domain_id="tenant-secret-456",
            auth_method="oidc",
            auth_strength="mfa",
        ),
        agent=AgentIdentity(
            agent_id="agent-secret-789",
            agent_version="v3",
            runtime_arn="arn:aws:bedrock-agentcore:region:account:runtime/private",
            release_id="release-secret",
            capabilities=("read", "decide"),
        ),
        workload=WorkloadIdentity(
            workload_id="workload-secret",
            kind=WorkloadKind.AGENTCORE,
            role_arn="arn:aws:iam::123456789012:role/private",
            environment="prod",
            region="us-west-2",
        ),
        job=JobIdentity(
            job_id="job-secret",
            application_id="application-secret",
            authority_id="authority-secret",
            authority_version=4,
            policy_session_id="policy-session-secret",
        ),
        request_id="request-secret",
    )


def _request() -> AuthorizationRequest:
    return AuthorizationRequest(
        context=_identity(),
        action="resource:read",
        resource_type="Record",
        resource_id="record-secret",
    )


def test_provider_projects_only_safe_references_and_bounded_classifications() -> None:
    provider = IdentityEvidenceProvider(ReferenceFactory())
    evidence = provider.context(_identity())
    serialized = evidence.model_dump_json()
    fields = provider.flat_fields(evidence)

    for secret in (
        "principal-secret-123",
        "tenant-secret-456",
        "agent-secret-789",
        "workload-secret",
        "job-secret",
        "application-secret",
        "authority-secret",
        "policy-session-secret",
        "request-secret",
        "arn:aws:",
    ):
        assert secret not in serialized
    assert fields["identity_principal_ref"].startswith("ref_")
    assert fields["identity_authority_ref"].startswith("ref_")
    assert fields["identity_principal_type"] == "human"
    assert fields["identity_workload_kind"] == "agentcore"
    assert fields["identity_capability_count"] == 2
    assert "identity_agent_id" not in fields
    assert "identity_job_id" not in fields


def test_provider_can_emit_classification_only_without_reference_factory() -> None:
    provider = IdentityEvidenceProvider()
    evidence = provider.context(_identity())
    fields = provider.flat_fields(evidence)

    assert evidence.references == ()
    assert fields == {
        "identity_agent_version": "v3",
        "identity_auth_method": "oidc",
        "identity_auth_strength": "mfa",
        "identity_authority_version": 4,
        "identity_capability_count": 2,
        "identity_environment": "prod",
        "identity_principal_type": "human",
        "identity_region": "us-west-2",
        "identity_workload_kind": "agentcore",
    }


def test_unbounded_or_sensitive_classification_text_is_not_copied() -> None:
    provider = IdentityEvidenceProvider(ReferenceFactory())
    request = _request()
    decision = StaticAuthorizer(
        DecisionEffect.DENY,
        reason="denied because applicant email is private@example.com",
    ).authorize(request)

    evidence = provider.authorization_decision(request, decision)

    assert evidence.attribute("identity_decision_reason") == "unclassified"
    assert "private@example.com" not in evidence.model_dump_json()


def test_authorization_and_response_release_include_decision_and_audit_refs() -> None:
    provider = IdentityEvidenceProvider(ReferenceFactory())
    audit = CaptureAudit()
    telemetry = CaptureTelemetry()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=audit,
        evidence_provider=provider,
        telemetry_sink=telemetry,
    )

    decision = service.authorize(_request())
    evidence = telemetry.events[0]
    release = provider.response_release(_request(), decision, audit_event=audit.events[0])
    fields = provider.flat_fields(release)

    assert evidence.event_type == "identity.authorization.allowed"
    assert release.event_type == "identity.response-release.allowed"
    assert fields["identity_decision_ref"].startswith("ref_")
    assert fields["identity_audit_event_ref"].startswith("ref_")
    assert fields["identity_resource_ref"].startswith("ref_")
    assert fields["identity_decision_effect"] == "ALLOW"


def test_optional_telemetry_failure_never_replaces_or_blocks_durable_audit() -> None:
    audit = CaptureAudit()
    metrics = CaptureMetrics()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=audit,
        metric_sink=metrics,
        evidence_provider=IdentityEvidenceProvider(ReferenceFactory()),
        telemetry_sink=CaptureTelemetry(broken=True),
    )

    assert service.authorize(_request()).effect == DecisionEffect.ALLOW
    assert len(audit.events) == 1
    assert "TelemetryWriteFailures" in metrics.names


def test_required_durable_audit_failure_remains_fail_closed_before_telemetry() -> None:
    telemetry = CaptureTelemetry()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=BrokenAudit(),
        evidence_provider=IdentityEvidenceProvider(ReferenceFactory()),
        telemetry_sink=telemetry,
    )

    with pytest.raises(AuditWriteError):
        service.authorize(_request())
    assert telemetry.events == []


def test_generic_evidence_audit_is_explicit_and_independent() -> None:
    sink = CaptureEvidenceAudit()
    publisher = IdentityEvidencePublisher(audit_sink=sink)
    evidence = IdentityEvidenceProvider(ReferenceFactory()).context(_identity())

    publisher.audit(evidence)

    assert sink.events == [evidence]
    with pytest.raises(RuntimeError, match="not configured"):
        IdentityEvidencePublisher().audit(evidence)


def test_identity_source_has_no_observability_or_application_imports() -> None:
    forbidden_roots = {"agentic_harness.shared.observability", "app"}
    violations: list[str] = []
    for path in _SOURCE.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                if name.split(".", 1)[0] in forbidden_roots:
                    violations.append(f"{path.relative_to(_SOURCE)} imports {name}")

    assert violations == []
