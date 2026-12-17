"""End-to-end authority-version propagation across a hop (identity authorization).

Proves the full loop: a job-bound IdentityContext is serialized onto the wire
(headers + payload), restored on the receiving side, and then authorized against
the durable RunAuthority store — so a version bump / revocation on the server
denies on the next hop even though the traveling bearer still pins the old
version. This is the "propagate the revocation/version bump across every hop"
guarantee: propagation carries the pinned version, and store-backed
revalidation at the receiver makes the durable version authoritative.
"""

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.shared.identity import (
    AgentIdentity,
    AuthorizationRequest,
    DecisionEffect,
    IdentityContext,
    JobIdentity,
    PrincipalIdentity,
    PrincipalType,
    RunAuthority,
    RunAuthorityAuthorizer,
    WorkloadIdentity,
)
from agentic_harness.shared.identity.aws.dynamodb import InMemoryRunAuthorityStore
from agentic_harness.shared.identity.models import WorkloadKind
from agentic_harness.shared.identity.propagation import (
    identity_from_headers,
    identity_from_payload,
    propagation_headers,
    propagation_payload,
)


def _bind_agent_workload(identity: IdentityContext) -> IdentityContext:
    return identity.with_agent(AgentIdentity(agent_id="supervisor")).with_workload(
        WorkloadIdentity(workload_id="wl-1", kind=WorkloadKind.AGENTCORE)
    )


def _principal() -> PrincipalIdentity:
    return PrincipalIdentity(
        principal_type=PrincipalType.HUMAN,
        subject_key="user-1",
        issuer_id="https://issuer.example",
        tenant_id="tenant-1",
    )


def _authority(version: int) -> RunAuthority:
    now = datetime.now(UTC)
    return RunAuthority(
        authority_id="ra-1",
        authority_version=version,
        job_id="job-1",
        application_id="app-1",
        tenant_id="tenant-1",
        initiating_principal_key="user-1",
        purpose="test",
        permitted_agents=("supervisor",),
        permitted_workloads=("wl-1",),
        permitted_actions=("agent:*",),
        permitted_resources=("Agent:*",),
        not_before=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=1),
    )


def _traveling_context(version: int) -> IdentityContext:
    return IdentityContext(
        principal=_principal(),
        job=JobIdentity(
            job_id="job-1",
            application_id="app-1",
            authority_id="ra-1",
            authority_version=version,
            policy_session_id="12345678-1234-1234-1234-123456789012",
        ),
    )


def _round_trip_via_headers(identity: IdentityContext) -> IdentityContext:
    restored = identity_from_headers(propagation_headers(identity))
    # Headers carry only safe refs (job/authority), not the principal — re-attach
    # the principal the receiver authenticated locally to complete the context.
    return restored.model_copy(update={"principal": identity.principal})


def _round_trip_via_payload(identity: IdentityContext) -> IdentityContext:
    restored = identity_from_payload(propagation_payload(identity))
    return restored.model_copy(update={"principal": identity.principal})


@pytest.mark.parametrize("round_trip", [_round_trip_via_headers, _round_trip_via_payload])
def test_current_version_propagates_and_authorizes(round_trip):
    store = InMemoryRunAuthorityStore()
    store.put(_authority(version=2))
    authorizer = RunAuthorityAuthorizer(store)

    received = round_trip(_traveling_context(version=2))
    assert received.job.authority_version == 2  # version survived the hop

    decision = authorizer.authorize(
        AuthorizationRequest(
            context=_bind_agent_workload(received),
            action="agent:invoke",
            resource_type="Agent",
            resource_id="data_extractor",
        )
    )
    assert decision.effect == DecisionEffect.ALLOW


@pytest.mark.parametrize("round_trip", [_round_trip_via_headers, _round_trip_via_payload])
def test_bumped_authority_denies_stale_traveling_version(round_trip):
    store = InMemoryRunAuthorityStore()
    store.put(_authority(version=1))
    store.bump_version("ra-1")  # server-side bump -> latest is now v2
    authorizer = RunAuthorityAuthorizer(store)

    # The hop still carries the old pinned version 1.
    received = round_trip(_traveling_context(version=1))
    assert received.job.authority_version == 1

    decision = authorizer.authorize(
        AuthorizationRequest(
            context=_bind_agent_workload(received),
            action="agent:invoke",
            resource_type="Agent",
            resource_id="data_extractor",
        )
    )
    assert decision.effect == DecisionEffect.DENY
    assert decision.reason == "authority_version_stale"


@pytest.mark.parametrize("round_trip", [_round_trip_via_headers, _round_trip_via_payload])
def test_revoked_authority_denies_on_next_hop(round_trip):
    store = InMemoryRunAuthorityStore()
    store.put(_authority(version=1))
    store.revoke("ra-1")  # revocation appends a REVOKED v2
    authorizer = RunAuthorityAuthorizer(store)

    received = round_trip(_traveling_context(version=1))
    decision = authorizer.authorize(
        AuthorizationRequest(
            context=_bind_agent_workload(received),
            action="agent:invoke",
            resource_type="Agent",
            resource_id="data_extractor",
        )
    )
    assert decision.effect == DecisionEffect.DENY
    assert decision.reason == "authority_version_stale"
