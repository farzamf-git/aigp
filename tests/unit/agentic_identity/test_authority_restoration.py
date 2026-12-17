"""Reusable delegated and system authority behavior."""

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.shared.identity import (
    AgentIdentity,
    AuthorityIdentityResolver,
    AuthorityResolutionError,
    AuthorizationRequest,
    DecisionEffect,
    EnforcementMode,
    IdentityContext,
    JobIdentity,
    RunAuthority,
    RunAuthorityAuthorizer,
    SystemAuthorityPolicy,
    SystemWorkloadAuthorityScope,
    WorkloadIdentity,
    WorkloadKind,
    current_identity,
)
from agentic_harness.shared.identity.aws import InMemoryRunAuthorityStore


def _authority() -> RunAuthority:
    now = datetime(2026, 9, 27, tzinfo=UTC)
    return RunAuthority(
        authority_id="ra-1",
        authority_version=1,
        job_id="job-1",
        application_id="app-1",
        tenant_id="tenant-1",
        initiating_principal_key="principal-1",
        purpose="test",
        not_before=now,
        expires_at=now + timedelta(minutes=5),
    )


def test_resolver_restores_only_exact_server_side_authority() -> None:
    store = InMemoryRunAuthorityStore()
    store.put(_authority())
    resolver = AuthorityIdentityResolver(
        store,
        require_authority=True,
        clock=lambda: datetime(2026, 9, 27, tzinfo=UTC),
    )
    restored = resolver.resolve(
        IdentityContext(
            job=JobIdentity(
                job_id="job-1",
                application_id="app-1",
                authority_id="ra-1",
                authority_version=1,
            )
        )
    )

    assert restored is not None
    assert restored.principal is not None
    assert restored.principal.subject_key == "principal-1"

    with pytest.raises(AuthorityResolutionError, match="application"):
        resolver.resolve(
            IdentityContext(
                job=JobIdentity(
                    job_id="job-1",
                    application_id="other",
                    authority_id="ra-1",
                    authority_version=1,
                )
            )
        )

    store.revoke("ra-1")
    with pytest.raises(AuthorityResolutionError, match="version"):
        resolver.resolve(
            IdentityContext(
                job=JobIdentity(
                    job_id="job-1",
                    application_id="app-1",
                    authority_id="ra-1",
                    authority_version=1,
                )
            )
        )


def test_system_scope_issues_binds_and_revokes_least_privilege_authority() -> None:
    now = datetime(2026, 9, 27, tzinfo=UTC)
    store = InMemoryRunAuthorityStore()
    base = IdentityContext(
        agent=AgentIdentity(agent_id="system-worker"),
        workload=WorkloadIdentity(
            workload_id="arn:aws:iam::123456789012:role/system-worker",
            kind=WorkloadKind.IAM,
        ),
    )
    scope = SystemWorkloadAuthorityScope(
        base_identity=base,
        agent_id="system-worker",
        store=store,
        policy=SystemAuthorityPolicy(
            purpose="background-evaluation",
            tenant_id="system",
            permitted_agents=("system-worker",),
            permitted_workloads=(base.workload.workload_id,),
            permitted_actions=("evaluation:run", "evaluation:publish"),
            permitted_resources=("Evaluation:job-1", "Report:job-1"),
            policy_version="evaluation/v1",
        ),
        authority_namespace="evaluation",
        clock=lambda: now,
        id_factory=lambda: "fixed",
    )

    with scope.bind() as identity:
        assert current_identity() == identity
        assert identity.job is not None
        authority = store.get("ra-evaluation-fixed", 1)
        assert authority is not None
        assert authority.permitted_actions == ()
        assert authority.permitted_resources == ()
        assert len(authority.actor_grants) == 1
        assert authority.actor_bindings == (authority.actor_grants[0].actor_binding,)
        assert authority.actor_bindings[0].compatibility_binding is False
        assert {
            (permission.action, permission.resource)
            for permission in authority.actor_grants[0].permission_scopes
        } == {
            ("evaluation:run", "Evaluation:job-1"),
            ("evaluation:publish", "Report:job-1"),
        }

        authorizer = RunAuthorityAuthorizer(
            store,
            clock=lambda: now,
            enforcement_mode=EnforcementMode.ENFORCE,
        )

        def authorize(
            context: IdentityContext,
            *,
            action: str = "evaluation:run",
            resource_type: str = "Evaluation",
            resource_id: str = "job-1",
        ):
            return authorizer.authorize(
                AuthorizationRequest(
                    context=context,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                )
            )

        assert authorize(identity).effect == DecisionEffect.ALLOW
        assert (
            authorize(
                identity,
                action="evaluation:publish",
                resource_type="Report",
            ).effect
            == DecisionEffect.ALLOW
        )

        mismatched_agent = identity.model_copy(
            update={"agent": AgentIdentity(agent_id="other-worker")}
        )
        assert authorize(mismatched_agent).effect == DecisionEffect.DENY

        mismatched_workload = identity.model_copy(
            update={
                "workload": WorkloadIdentity(
                    workload_id="arn:aws:iam::123456789012:role/other-worker",
                    kind=WorkloadKind.IAM,
                )
            }
        )
        assert authorize(mismatched_workload).effect == DecisionEffect.DENY
        assert authorize(identity, action="evaluation:delete").effect == DecisionEffect.DENY
        assert (
            authorize(identity, resource_type="Evaluation", resource_id="other").effect
            == DecisionEffect.DENY
        )
        # Equal-length policy inputs are paired by position, never expanded
        # into a Cartesian action/resource grant.
        assert (
            authorize(
                identity,
                action="evaluation:run",
                resource_type="Report",
            ).effect
            == DecisionEffect.DENY
        )

    assert current_identity() is None
    assert store.get("ra-evaluation-fixed").status.value == "revoked"


def test_system_policy_rejects_ambiguous_many_to_many_permission_scope() -> None:
    with pytest.raises(ValueError, match="ambiguous"):
        SystemAuthorityPolicy(
            purpose="background-evaluation",
            tenant_id="system",
            permitted_agents=("system-worker",),
            permitted_workloads=("system-workload",),
            permitted_actions=("evaluation:run", "evaluation:publish"),
            permitted_resources=("Evaluation:a", "Evaluation:b", "Evaluation:c"),
            policy_version="evaluation/v1",
        )
