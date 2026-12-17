from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentic_harness.control_plane.gateway import (
    GatewayProtocolError,
    McpTargetDefinition,
    TargetAuthorizationMode,
    TargetIdentityPolicy,
    call_tool_sigv4,
)
from agentic_harness.control_plane.gateway.protocol import correlation_headers
from agentic_harness.control_plane.gateway.testing import (
    RecordingTransport,
    StaticSigner,
    json_response,
)
from agentic_harness.shared.identity import (
    AuthorizationDenied,
    DecisionEffect,
    EnforcementMode,
    IdentityContext,
    IdentityService,
    JobIdentity,
    StaticAuthorizer,
)
from agentic_harness.shared.observability import IdentityEvidence, identity_evidence_scope


@pytest.fixture(autouse=True)
def fixed_mcp_request_id(monkeypatch):
    monkeypatch.setattr(
        "agentic_harness.control_plane.gateway.targets.mcp.client.uuid",
        SimpleNamespace(uuid4=lambda: SimpleNamespace(hex="1")),
    )


def _identity() -> IdentityContext:
    return IdentityContext(
        job=JobIdentity(
            job_id="job-1",
            application_id="application-1",
            authority_id="authority-1",
            authority_version=1,
            policy_session_id="policy-session-1",
        )
    )


def test_canonical_journey_header_preserves_legacy_alias() -> None:
    assert correlation_headers(journey_id="jrn-1")["baggage"] == (
        "journey_id=jrn-1,application_job_id=jrn-1"
    )
    with pytest.raises(GatewayProtocolError, match="same journey"):
        correlation_headers(journey_id="jrn-1", application_job_id="job-2")


def test_gateway_emits_selection_authorization_and_delegation_evidence() -> None:
    evidence = []
    transport = RecordingTransport(
        [json_response('{"jsonrpc":"2.0","id":"1","result":{"structuredContent":{"ok":true}}}')]
    )
    with identity_evidence_scope(
        IdentityEvidence(
            authority_ref="safe-authority-ref",
            principal_ref="safe-principal-ref",
        )
    ):
        call_tool_sigv4(
            "https://gateway.example/mcp",
            "status",
            {},
            "us-east-1",
            journey_id="jrn-1",
            target_definition=McpTargetDefinition(
                name="status",
                identity=TargetIdentityPolicy(
                    authorization_mode=(
                        TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
                    ),
                    require_identity=True,
                ),
            ),
            identity_service=IdentityService(
                mode=EnforcementMode.ENFORCE,
                authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
            ),
            identity=_identity(),
            signer=StaticSigner(),
            transport=transport,
            evidence_sink=evidence.append,
        )

    assert [item.event for item in evidence] == [
        "gateway.target.selected",
        "authorization.allowed",
        "identity.delegation.created",
    ]
    assert evidence[1].journey.journey_id == "jrn-1"
    assert evidence[1].identity.authority_ref == "safe-authority-ref"
    assert evidence[1].identity.principal_ref == "safe-principal-ref"
    assert evidence[1].identity.decision_ref is not None
    assert "application-1" not in evidence[1].model_dump_json()
    assert "authority-1" not in evidence[1].model_dump_json()
    baggage = transport.requests[0]["headers"]["baggage"].split(",")
    assert "journey_id=jrn-1" in baggage
    assert "application_job_id=jrn-1" in baggage


def test_denied_authorization_emits_evidence_without_transport() -> None:
    evidence = []
    transport = RecordingTransport([])

    with pytest.raises(AuthorizationDenied):
        call_tool_sigv4(
            "https://gateway.example/mcp",
            "status",
            {},
            "us-east-1",
            journey_id="jrn-1",
            target_definition=McpTargetDefinition(
                name="status",
                identity=TargetIdentityPolicy(
                    authorization_mode=(
                        TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
                    ),
                    require_identity=True,
                ),
            ),
            identity_service=IdentityService(
                mode=EnforcementMode.ENFORCE,
                authorizer=StaticAuthorizer(DecisionEffect.DENY),
            ),
            identity=_identity(),
            signer=StaticSigner(),
            transport=transport,
            evidence_sink=evidence.append,
        )

    assert transport.requests == []
    assert [item.event for item in evidence] == [
        "gateway.target.selected",
        "authorization.denied",
    ]
