"""Identity propagation into governed context-source authorization."""

from __future__ import annotations

from agentic_harness.shared.context import (
    ContextConnectionProfile,
    ContextProviderKind,
    ContextSourceDefinition,
    ContextSourceQuery,
)
from agentic_harness.shared.contracts import SafeReference
from agentic_harness.shared.identity import (
    AgentIdentity,
    AuthorizationDecision,
    DecisionEffect,
    EnforcementMode,
    IdentityContext,
    IdentityService,
    JobIdentity,
    PrincipalIdentity,
    PrincipalType,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.integrations.context_sources import (
    IdentityContextScopeResolver,
    IdentityContextSourceAuthorizer,
)


class _RecordingAuthorizer:
    def __init__(self) -> None:
        self.requests = []

    def authorize(self, request):
        self.requests.append(request)
        return AuthorizationDecision(effect=DecisionEffect.ALLOW, reason="allowed")


def _identity() -> IdentityContext:
    return IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="principal:opaque",
            security_domain_id="security-domain:internal",
            tenant_id="tenant:one",
        ),
        agent=AgentIdentity(agent_id="agent:supervisor"),
        workload=WorkloadIdentity(
            workload_id="workload:supervisor",
            kind=WorkloadKind.LOCAL,
        ),
        job=JobIdentity(
            job_id="job:one",
            application_id="application:one",
            authority_id="authority:one",
            authority_version=4,
        ),
    )


def _reference(kind: str, purpose: str, value: str, security_domain: str):
    return SafeReference(
        value=f"opaque:{kind}:{value}",
        kind=kind,
        purpose=purpose,
        environment="test",
        security_domain="internal",
    )


def test_identity_scope_and_authorizer_preserve_all_identity_layers() -> None:
    identity = _identity()
    scope = IdentityContextScopeResolver(
        _reference,
        identity_provider=lambda: identity,
    ).resolve()
    recorder = _RecordingAuthorizer()
    adapter = IdentityContextSourceAuthorizer(
        IdentityService(
            mode=EnforcementMode.ENFORCE,
            authorizer=recorder,
            audit_required=False,
        ),
        identity_provider=lambda: identity,
    )
    definition = ContextSourceDefinition(
        source_id="enterprise_policy",
        provider=ContextProviderKind.ENTERPRISE_SEARCH,
        profile=ContextConnectionProfile.USER_DELEGATED,
        trust="authenticated",
        require_user_context=True,
        allowed_purposes=frozenset({"human_review"}),
        allowed_destinations=frozenset({"operator_assistant"}),
    )
    query = ContextSourceQuery(
        query_id="query-opaque-123",
        source_id=definition.source_id,
        purpose="human_review",
        destination="operator_assistant",
        query="Find the approved exception procedure.",
    )

    decision = adapter.authorize(definition, query, scope)

    assert decision.allowed is True
    assert scope.principal_ref is not None
    assert scope.authority_version == 4
    mapped = recorder.requests[0]
    assert mapped.action == "context:source:search"
    assert mapped.resource == "ContextSource:enterprise_policy"
    assert mapped.resource_context.tenant_id == "tenant:one"
    assert mapped.attributes["purpose"] == "human_review"
