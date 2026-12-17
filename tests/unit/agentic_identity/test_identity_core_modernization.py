"""Provider-neutral identity-core modernization behavior."""

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.shared.identity import (
    ActorBinding,
    ActorPermissionScope,
    ActorScopedGrant,
    AgentIdentity,
    AuthenticationEvidence,
    AuthorizationRequest,
    EnforcementMode,
    IdentityContext,
    IdentityProviderKind,
    InvocationContext,
    JobIdentity,
    ResourceContext,
    RunAuthority,
    RunAuthorityAuthorizer,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.aws.dynamodb import InMemoryRunAuthorityStore
from agentic_harness.shared.identity.config import OidcConfig


def _authority(**updates) -> RunAuthority:
    now = datetime.now(UTC)
    values = {
        "authority_id": "authority-1",
        "authority_version": 1,
        "job_id": "job-1",
        "application_id": "resource-1",
        "tenant_id": "domain-1",
        "initiating_principal_key": "principal-1",
        "purpose": "process-request",
        "not_before": now - timedelta(seconds=1),
        "expires_at": now + timedelta(minutes=5),
        "permitted_actions": ("resource:read",),
        "permitted_resources": ("Resource:resource-1",),
    }
    values.update(updates)
    return RunAuthority(**values)


def test_exact_actor_bindings_prevent_agent_workload_cross_product():
    authority = _authority(
        actor_bindings=(
            ActorBinding(agent_id="agent-a", workload_id="workload-a"),
            ActorBinding(agent_id="agent-b", workload_id="workload-b"),
        )
    )
    now = datetime.now(UTC)

    assert authority.permits(
        agent_id="agent-a",
        workload_id="workload-a",
        action="resource:read",
        resource="Resource:resource-1",
        now=now,
    )
    assert not authority.permits(
        agent_id="agent-a",
        workload_id="workload-b",
        action="resource:read",
        resource="Resource:resource-1",
        now=now,
    )


def test_authorizer_enforces_actor_scoped_grants_without_cross_actor_leakage():
    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    store.put(
        _authority(
            actor_grants=(
                ActorScopedGrant(
                    actor_binding=ActorBinding(
                        agent_id="publisher",
                        workload_id="publisher-workload",
                    ),
                    permission_scopes=(
                        ActorPermissionScope(
                            action="memory:write",
                            resource="MemoryNamespace:approved/",
                        ),
                    ),
                ),
                ActorScopedGrant(
                    actor_binding=ActorBinding(
                        agent_id="runner",
                        workload_id="runner-workload",
                    ),
                    permission_scopes=(
                        ActorPermissionScope(
                            action="phase:quality",
                            resource="Application:resource-1",
                        ),
                    ),
                ),
            ),
            permitted_actions=(),
            permitted_resources=(),
        )
    )
    context = IdentityContext(
        agent=AgentIdentity(agent_id="publisher"),
        workload=WorkloadIdentity(
            workload_id="publisher-workload",
            kind=WorkloadKind.LAMBDA,
        ),
        job=JobIdentity(
            job_id="job-1",
            application_id="resource-1",
            authority_id="authority-1",
            authority_version=1,
        ),
    )
    authorizer = RunAuthorityAuthorizer(
        store,
        clock=lambda: now,
        bind_initiating_principal=False,
        bind_tenant=False,
    )

    allowed = authorizer.authorize(
        AuthorizationRequest(
            context=context,
            action="memory:write",
            resource_type="MemoryNamespace",
            resource_id="approved/",
        )
    )
    denied = authorizer.authorize(
        AuthorizationRequest(
            context=context,
            action="phase:quality",
            resource_type="Application",
            resource_id="resource-1",
        )
    )

    assert allowed.permitted is True
    assert denied.permitted is False
    assert denied.reason == "authority_scope_or_state_denied"


def test_legacy_authority_lists_parse_as_visible_compatibility_bindings():
    authority = _authority(
        permitted_agents=("agent-a", "agent-b"),
        permitted_workloads=("workload-a", "workload-b"),
    )

    assert len(authority.actor_bindings) == 4
    assert all(binding.compatibility_binding for binding in authority.actor_bindings)
    assert {(binding.agent_id, binding.workload_id) for binding in authority.actor_bindings} == {
        ("agent-a", "workload-a"),
        ("agent-a", "workload-b"),
        ("agent-b", "workload-a"),
        ("agent-b", "workload-b"),
    }


def test_enforcing_authorizer_always_rejects_legacy_compatibility_bindings():
    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    store.put(
        _authority(
            permitted_agents=("agent-a",),
            permitted_workloads=("workload-a",),
        )
    )
    context = IdentityContext(
        agent=AgentIdentity(agent_id="agent-a"),
        workload=WorkloadIdentity(
            workload_id="workload-a",
            kind=WorkloadKind.AGENTCORE,
        ),
        job=JobIdentity(
            job_id="job-1",
            application_id="resource-1",
            authority_id="authority-1",
            authority_version=1,
        ),
    )
    request = AuthorizationRequest(
        context=context,
        action="resource:read",
        resource_type="Resource",
        resource_id="resource-1",
    )

    decision = RunAuthorityAuthorizer(
        store,
        clock=lambda: now,
        enforcement_mode=EnforcementMode.ENFORCE,
        # ENFORCE cannot be opted back into ambiguous Cartesian bindings.
        reject_compatibility_bindings=False,
    ).authorize(request)

    assert decision.reason == "legacy_actor_binding_rejected"


def test_log_only_authorizer_preserves_explicit_legacy_migration_path():
    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    store.put(
        _authority(
            permitted_agents=("agent-a",),
            permitted_workloads=("workload-a",),
        )
    )
    request = AuthorizationRequest(
        context=IdentityContext(
            agent=AgentIdentity(agent_id="agent-a"),
            workload=WorkloadIdentity(
                workload_id="workload-a",
                kind=WorkloadKind.AGENTCORE,
            ),
            job=JobIdentity(
                job_id="job-1",
                application_id="resource-1",
                authority_id="authority-1",
                authority_version=1,
            ),
        ),
        action="resource:read",
        resource_type="Resource",
        resource_id="resource-1",
    )

    decision = RunAuthorityAuthorizer(
        store,
        clock=lambda: now,
        enforcement_mode=EnforcementMode.LOG_ONLY,
    ).authorize(request)

    assert decision.permitted is True
    assert decision.reason == "run_authority_allowed"


def test_actor_binding_matches_deployment_attestation_fields():
    expected = ActorBinding(
        agent_id="agent-a",
        workload_id="workload-a",
        runtime_arn="arn:runtime:a",
        image_digest="sha256:release-a",
        role_arn="arn:aws:iam::123456789012:role/agent-a",
        capabilities=("read",),
    )
    actual = ActorBinding.from_identities(
        AgentIdentity(
            agent_id="agent-a",
            runtime_arn="arn:runtime:a",
            image_digest="sha256:release-a",
            capabilities=("read", "summarize"),
        ),
        WorkloadIdentity(
            workload_id="workload-a",
            kind=WorkloadKind.AGENTCORE,
            role_arn="arn:aws:iam::123456789012:role/agent-a",
        ),
    )

    assert expected.matches(actual)
    assert not expected.matches(actual.model_copy(update={"image_digest": "sha256:unexpected"}))


def test_resource_and_invocation_context_are_generic_and_consistent():
    resource = ResourceContext(
        resource_type="Record",
        resource_id="record-1",
        security_domain_id="organization-1",
        classification="confidential",
    )
    invocation = InvocationContext(
        request_id="request-1",
        risk_band="elevated",
        authentication_freshness_seconds=300,
    )
    request = AuthorizationRequest(
        context=IdentityContext(),
        action="record:read",
        resource_type="Record",
        resource_id="record-1",
        resource_context=resource,
        invocation_context=invocation,
    )
    assert request.resource == "Record:record-1"

    with pytest.raises(ValueError, match="must match resource_context"):
        AuthorizationRequest.model_validate(
            {
                **request.model_dump(),
                "resource_id": "other-record",
            }
        )


def test_authentication_evidence_rejects_raw_unknown_fields():
    with pytest.raises(ValueError):
        AuthenticationEvidence(
            provider_kind=IdentityProviderKind.GENERIC_OIDC,
            issuer_id="https://issuer.example",
            raw_token="must-not-be-stored",
        )


def test_oidc_config_selects_provider_profile_and_requires_algorithms():
    config = OidcConfig(provider_kind="entra_id")
    assert config.provider_kind == IdentityProviderKind.ENTRA_ID

    with pytest.raises(ValueError, match="signing algorithm"):
        OidcConfig(allowed_algorithms=())
