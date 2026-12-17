from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.shared.identity import (
    ActorBinding,
    ActorPermissionScope,
    ActorScopedGrant,
    AgentIdentity,
    AuthorityStatus,
    IdentityContext,
    JobIdentity,
    PrincipalIdentity,
    PrincipalType,
    RunAuthority,
)
from agentic_harness.shared.identity.config import EnforcementMode, IdentityConfig


def _authority(**updates) -> RunAuthority:
    now = datetime.now(UTC)
    values = {
        "authority_id": "ra-1",
        "authority_version": 1,
        "job_id": "job-1",
        "application_id": "app-1",
        "tenant_id": "tenant-1",
        "initiating_principal_key": "principal-1",
        "purpose": "underwriting",
        "not_before": now - timedelta(seconds=1),
        "permitted_agents": ("extractor",),
        "permitted_actions": ("document:*",),
        "permitted_resources": ("Document:app-1/*",),
        "expires_at": now + timedelta(hours=1),
    }
    values.update(updates)
    return RunAuthority(**values)


def test_policy_session_id_is_validated():
    job = JobIdentity(job_id="job-1")
    assert len(job.policy_session_id) == 36
    with pytest.raises(ValueError):
        JobIdentity(job_id="job-1", policy_session_id="contains spaces")


def test_identity_models_are_immutable():
    principal = PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key="user-1")
    context = IdentityContext(principal=principal)
    with pytest.raises(Exception):
        context.principal = None


def test_run_authority_requires_exact_agent_action_and_resource():
    authority = _authority()
    now = datetime.now(UTC)
    assert authority.permits(
        agent_id="extractor",
        workload_id=None,
        action="document:read",
        resource="Document:app-1/source",
        now=now,
    )
    assert not authority.permits(
        agent_id="quality",
        workload_id=None,
        action="document:read",
        resource="Document:app-1/source",
        now=now,
    )
    assert not authority.permits(
        agent_id="extractor",
        workload_id=None,
        action="application:write",
        resource="Document:app-1/source",
        now=now,
    )
    assert not authority.permits(
        agent_id="extractor",
        workload_id=None,
        action="document:read",
        resource="Document:app-2/source",
        now=now,
    )


def test_actor_scoped_grants_do_not_union_privileges_between_actors():
    now = datetime.now(UTC)
    authority = _authority(
        permitted_agents=(),
        permitted_actions=(),
        permitted_resources=(),
        actor_grants=(
            ActorScopedGrant(
                actor_binding=ActorBinding(
                    agent_id="publisher",
                    workload_id="publisher-workload",
                ),
                permitted_actions=("memory:write",),
                permitted_resources=("MemoryNamespace:approved/",),
            ),
            ActorScopedGrant(
                actor_binding=ActorBinding(
                    agent_id="runner",
                    workload_id="runner-workload",
                ),
                permitted_actions=("phase:quality",),
                permitted_resources=("Application:app-1",),
            ),
        ),
    )

    assert authority.permits(
        agent_id="publisher",
        workload_id="publisher-workload",
        action="memory:write",
        resource="MemoryNamespace:approved/",
        now=now,
    )
    assert not authority.permits(
        agent_id="publisher",
        workload_id="publisher-workload",
        action="phase:quality",
        resource="Application:app-1",
        now=now,
    )
    assert not authority.permits(
        agent_id="runner",
        workload_id="runner-workload",
        action="memory:write",
        resource="MemoryNamespace:approved/",
        now=now,
    )
    restored = RunAuthority.model_validate_json(authority.model_dump_json())
    assert restored == authority


def test_actor_scoped_grant_matches_only_within_an_explicit_permission_pair():
    now = datetime.now(UTC)
    authority = _authority(
        permitted_agents=(),
        permitted_actions=(),
        permitted_resources=(),
        actor_grants=(
            ActorScopedGrant(
                actor_binding=ActorBinding(
                    agent_id="supervisor",
                    workload_id="supervisor-workload",
                ),
                permission_scopes=(
                    ActorPermissionScope(
                        action="phase:quality",
                        resource="Application:app-1",
                    ),
                    ActorPermissionScope(
                        action="tool:invoke",
                        resource="Tool:decision-update",
                    ),
                ),
            ),
        ),
    )

    for action, resource in (
        ("phase:quality", "Application:app-1"),
        ("tool:invoke", "Tool:decision-update"),
    ):
        assert authority.permits(
            agent_id="supervisor",
            workload_id="supervisor-workload",
            action=action,
            resource=resource,
            now=now,
        )
    for action, resource in (
        ("phase:quality", "Tool:decision-update"),
        ("tool:invoke", "Application:app-1"),
    ):
        assert not authority.permits(
            agent_id="supervisor",
            workload_id="supervisor-workload",
            action=action,
            resource=resource,
            now=now,
        )


def test_legacy_actor_grant_lists_migrate_without_cross_pair_leakage():
    grant = ActorScopedGrant.model_validate(
        {
            "actor_binding": {
                "agent_id": "supervisor",
                "workload_id": "supervisor-workload",
            },
            "permitted_actions": ["phase:quality", "tool:invoke"],
            "permitted_resources": ["Application:app-1", "Tool:decision-update"],
        }
    )

    assert grant.permission_scopes == (
        ActorPermissionScope(action="phase:quality", resource="Application:app-1"),
        ActorPermissionScope(action="tool:invoke", resource="Tool:decision-update"),
    )
    assert grant.permits(
        actor_binding=grant.actor_binding,
        action="phase:quality",
        resource="Application:app-1",
    )
    assert not grant.permits(
        actor_binding=grant.actor_binding,
        action="phase:quality",
        resource="Tool:decision-update",
    )


def test_legacy_actor_grant_rejects_ambiguous_permission_lists():
    with pytest.raises(ValueError, match="ambiguous"):
        ActorScopedGrant.model_validate(
            {
                "actor_binding": {
                    "agent_id": "supervisor",
                    "workload_id": "supervisor-workload",
                },
                "permitted_actions": ["phase:output", "phase:quality", "tool:invoke"],
                "permitted_resources": ["Application:app-1", "Tool:decision-update"],
            }
        )


def test_actor_scoped_grant_serializes_explicit_permission_scopes():
    grant = ActorScopedGrant(
        actor_binding=ActorBinding(
            agent_id="supervisor",
            workload_id="supervisor-workload",
        ),
        permission_scopes=(ActorPermissionScope(action="phase:*", resource="Application:app-1"),),
    )

    restored = ActorScopedGrant.model_validate_json(grant.model_dump_json())

    assert restored == grant
    assert restored.permitted_actions == ()
    assert restored.permitted_resources == ()


def test_actor_scoped_grants_cannot_mix_with_legacy_authority_scope():
    with pytest.raises(ValueError, match="legacy authority-wide scope"):
        _authority(
            actor_grants=(
                ActorScopedGrant(
                    actor_binding=ActorBinding(
                        agent_id="runner",
                        workload_id="runner-workload",
                    ),
                    permitted_actions=("phase:quality",),
                    permitted_resources=("Application:app-1",),
                ),
            ),
        )


def test_next_version_reruns_run_authority_validation():
    authority = _authority()

    with pytest.raises(ValueError, match="expires_at must be after not_before"):
        authority.next_version(expires_at=authority.not_before)


def test_next_version_accepts_an_explicit_issued_at():
    authority = _authority()
    issued_at = authority.issued_at + timedelta(seconds=1)

    successor = authority.next_version(issued_at=issued_at)

    assert successor.authority_version == authority.authority_version + 1
    assert successor.issued_at == issued_at


def test_next_version_rejects_invalid_actor_grant_and_legacy_scope_combination():
    authority = _authority()

    with pytest.raises(ValueError, match="legacy authority-wide scope"):
        authority.next_version(
            actor_grants=(
                ActorScopedGrant(
                    actor_binding=ActorBinding(
                        agent_id="runner",
                        workload_id="runner-workload",
                    ),
                    permission_scopes=(
                        ActorPermissionScope(
                            action="phase:quality",
                            resource="Application:app-1",
                        ),
                    ),
                ),
            )
        )


def test_run_authority_rejects_expired_or_revoked():
    now = datetime.now(UTC)
    expired = _authority(
        not_before=now - timedelta(hours=2),
        expires_at=now - timedelta(hours=1),
    )
    revoked = _authority(status=AuthorityStatus.REVOKED)
    for authority in (expired, revoked):
        assert not authority.permits(
            agent_id="extractor",
            workload_id=None,
            action="document:read",
            resource="Document:app-1/source",
            now=now,
        )


def test_enforce_config_requires_authority_avp_and_audit():
    with pytest.raises(ValueError, match="authority_table"):
        IdentityConfig(mode=EnforcementMode.ENFORCE)
    with pytest.raises(ValueError, match="avp_policy_store_id"):
        IdentityConfig(
            mode=EnforcementMode.ENFORCE,
            authority_table="authority",
        )
    config = IdentityConfig(
        mode=EnforcementMode.ENFORCE,
        authority_table="authority",
        avp_policy_store_id="store",
        audit_outbox_table="audit",
    )
    assert config.mode == EnforcementMode.ENFORCE


def test_identity_config_is_active_by_default_and_rejects_disabled():
    assert IdentityConfig().mode == EnforcementMode.LOG_ONLY
    with pytest.raises(ValueError, match="cannot be disabled"):
        IdentityConfig(mode=EnforcementMode.DISABLED)


def test_context_copy_adds_agent_without_mutating_original():
    original = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.SERVICE,
            subject_key="service-1",
        )
    )
    updated = original.with_agent(AgentIdentity(agent_id="supervisor"))
    assert original.agent is None
    assert updated.agent.agent_id == "supervisor"
