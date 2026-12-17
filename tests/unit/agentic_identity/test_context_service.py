from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.shared.identity import (
    AgentIdentity,
    AuthorizationDenied,
    AuthorizationRequest,
    AuthorizationRoute,
    CompositeAuthorizer,
    ContextAuthorizer,
    DecisionEffect,
    EnforcementMode,
    IdentityContext,
    IdentityService,
    JobIdentity,
    PrincipalIdentity,
    PrincipalType,
    RoutingAuthorizer,
    RunAuthority,
    RunAuthorityAuthorizer,
    StaticAuthorizer,
)
from agentic_harness.shared.identity.aws.dynamodb import InMemoryRunAuthorityStore
from agentic_harness.shared.identity.context import current_identity, identity_scope
from agentic_harness.shared.identity.errors import AuditWriteError


class AuditCollector:
    def __init__(self):
        self.events = []

    def write(self, event):
        self.events.append(event)


class BrokenAudit:
    def write(self, event):
        raise RuntimeError("audit unavailable")


def _request(context: IdentityContext) -> AuthorizationRequest:
    return AuthorizationRequest(
        context=context,
        action="document:read",
        resource_type="Document",
        resource_id="app-1/source",
    )


def test_identity_scope_is_nested_and_resets():
    outer = IdentityContext(agent=AgentIdentity(agent_id="outer"))
    inner = IdentityContext(agent=AgentIdentity(agent_id="inner"))
    assert current_identity() is None
    with identity_scope(outer):
        assert current_identity().agent.agent_id == "outer"
        with identity_scope(inner):
            assert current_identity().agent.agent_id == "inner"
        assert current_identity().agent.agent_id == "outer"
    assert current_identity() is None


def test_disabled_mode_is_explicitly_not_enforced_but_audited():
    audit = AuditCollector()
    service = IdentityService(mode=EnforcementMode.DISABLED, audit_sink=audit)
    decision = service.authorize(_request(IdentityContext()))
    assert decision.effect == DecisionEffect.NOT_APPLICABLE
    assert decision.permitted
    assert audit.events[0].outcome == "NOT_APPLICABLE"


def test_log_only_records_deny_without_blocking():
    audit = AuditCollector()
    service = IdentityService(
        mode=EnforcementMode.LOG_ONLY,
        authorizer=StaticAuthorizer(DecisionEffect.DENY, "shadow_deny"),
        audit_sink=audit,
    )
    decision = service.authorize(_request(IdentityContext()))
    assert decision.effect == DecisionEffect.DENY
    assert not decision.enforced
    assert decision.permitted


def test_enforce_mode_denies_and_writes_evidence():
    audit = AuditCollector()
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.DENY, "policy_deny"),
        audit_sink=audit,
    )
    with pytest.raises(AuthorizationDenied) as exc:
        service.authorize(_request(IdentityContext()))
    assert exc.value.reason == "policy_deny"
    assert audit.events[0].reason_class == "policy_deny"


def test_required_audit_failure_blocks_enforced_allow():
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=BrokenAudit(),
        audit_required=True,
    )
    with pytest.raises(AuditWriteError):
        service.authorize(_request(IdentityContext()))


def test_required_audit_failure_is_logged(caplog):
    service = IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=StaticAuthorizer(DecisionEffect.ALLOW),
        audit_sink=BrokenAudit(),
        audit_required=True,
    )

    with caplog.at_level("ERROR"), pytest.raises(AuditWriteError):
        service.authorize(_request(IdentityContext()))

    assert "authorization audit write failed" in caplog.text


def test_run_authority_authorizer_binds_job_agent_action_and_resource():
    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    store.put(
        RunAuthority(
            authority_id="ra-1",
            authority_version=1,
            job_id="job-1",
            application_id="app-1",
            tenant_id="tenant-1",
            initiating_principal_key="user-1",
            purpose="underwriting",
            not_before=now - timedelta(seconds=1),
            permitted_agents=("extractor",),
            permitted_actions=("document:read",),
            permitted_resources=("Document:app-1/source",),
            expires_at=now + timedelta(hours=1),
        )
    )
    context = IdentityContext(
        agent=AgentIdentity(agent_id="extractor"),
        job=JobIdentity(
            job_id="job-1",
            application_id="app-1",
            authority_id="ra-1",
            authority_version=1,
        ),
    )
    authorizer = RunAuthorityAuthorizer(store, clock=lambda: now)
    assert authorizer.authorize(_request(context)).effect == DecisionEffect.ALLOW
    wrong = context.with_agent(AgentIdentity(agent_id="quality"))
    assert authorizer.authorize(_request(wrong)).effect == DecisionEffect.DENY


def test_run_authority_rejects_stale_active_version_after_revocation():
    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    common = dict(
        authority_id="ra-revoked",
        job_id="job-1",
        application_id="app-1",
        tenant_id="tenant-1",
        initiating_principal_key="user-1",
        purpose="underwriting",
        permitted_agents=("extractor",),
        permitted_actions=("document:read",),
        permitted_resources=("Document:app-1/source",),
        not_before=now - timedelta(seconds=1),
        expires_at=now + timedelta(hours=1),
    )
    store.put(RunAuthority(authority_version=1, **common))
    from agentic_harness.shared.identity import AuthorityStatus

    store.put(
        RunAuthority(
            authority_version=2,
            status=AuthorityStatus.REVOKED,
            revoked_at=now,
            **common,
        )
    )
    context = IdentityContext(
        agent=AgentIdentity(agent_id="extractor"),
        job=JobIdentity(
            job_id="job-1",
            application_id="app-1",
            authority_id="ra-revoked",
            authority_version=1,
        ),
    )
    decision = RunAuthorityAuthorizer(store, clock=lambda: now).authorize(_request(context))
    assert decision.effect == DecisionEffect.DENY
    assert decision.reason == "authority_version_stale"


def test_run_authority_requires_exact_version_and_binds_present_principal_and_tenant():
    now = datetime.now(UTC)
    store = InMemoryRunAuthorityStore()
    store.put(
        RunAuthority(
            authority_id="ra-bound",
            authority_version=1,
            job_id="job-1",
            application_id="app-1",
            tenant_id="tenant-1",
            initiating_principal_key="user-1",
            purpose="underwriting",
            permitted_actions=("document:read",),
            permitted_resources=("Document:app-1/source",),
            expires_at=now + timedelta(hours=1),
        )
    )
    missing_version = IdentityContext(
        job=JobIdentity(job_id="job-1", application_id="app-1", authority_id="ra-bound")
    )
    authorizer = RunAuthorityAuthorizer(store, clock=lambda: now)
    assert authorizer.authorize(_request(missing_version)).reason == "authority_version_missing"

    wrong_principal = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="other-user",
            tenant_id="tenant-1",
        ),
        job=JobIdentity(
            job_id="job-1",
            application_id="app-1",
            authority_id="ra-bound",
            authority_version=1,
        ),
    )
    assert authorizer.authorize(_request(wrong_principal)).reason == "initiating_principal_mismatch"

    wrong_tenant = wrong_principal.model_copy(
        update={
            "principal": PrincipalIdentity(
                principal_type=PrincipalType.HUMAN,
                subject_key="user-1",
                tenant_id="tenant-2",
            )
        }
    )
    assert authorizer.authorize(_request(wrong_tenant)).reason == "tenant_mismatch"


def test_routing_and_composite_authorizers_apply_boundary_specific_requirements():
    authorizer = RoutingAuthorizer(
        AuthorizationRoute(
            action_patterns=("application:*",),
            authorizer=ContextAuthorizer(require_principal=True, require_workload=False),
        ),
        AuthorizationRoute(
            action_patterns=("phase:*",),
            authorizer=CompositeAuthorizer(
                ContextAuthorizer(
                    require_workload=False,
                    require_job=True,
                    require_authority=True,
                    require_authority_version=True,
                ),
                StaticAuthorizer(DecisionEffect.ALLOW, "policy_allow"),
            ),
        ),
    )
    api = AuthorizationRequest(
        context=IdentityContext(
            principal=PrincipalIdentity(
                principal_type=PrincipalType.HUMAN,
                subject_key="user-1",
            )
        ),
        action="application:read",
        resource_type="Application",
        resource_id="app-1",
    )
    assert authorizer.authorize(api).effect == DecisionEffect.ALLOW
    phase = AuthorizationRequest(
        context=IdentityContext(
            job=JobIdentity(
                job_id="job-1",
                authority_id="ra-1",
                authority_version=1,
            )
        ),
        action="phase:extraction",
        resource_type="Application",
        resource_id="app-1",
    )
    assert authorizer.authorize(phase).effect == DecisionEffect.ALLOW
    unknown = phase.model_copy(update={"action": "unknown:action"})
    assert authorizer.authorize(unknown).reason == "authorization_route_missing"
