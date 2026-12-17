"""Cross-Harness RAG integrations remain exact, modular, and content-free."""

from __future__ import annotations

import pytest

from agentic_harness.execution.cache import (
    CacheEvidence,
    CacheIntegration,
    CacheKeyFactory,
    InMemoryCacheBackend,
    scope_from_identity,
)
from agentic_harness.execution.rag import (
    IdentityRAGAuthorizer,
    RAGAction,
    RAGAuthorizationError,
    RAGAuthorizationRequest,
    RAGContextLimits,
    RAGGovernance,
    RAGToolRequest,
    compile_evidence_context,
    compose_rag_service,
    evidence_set_to_context_fragments,
)
from agentic_harness.shared.context import (
    ContextCompilationPlan,
    ContextCompiler,
    ContextDestination,
    ContextSourceKind,
    ContextTrustLevel,
    DelegationManifest,
)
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
from agentic_harness.shared.observability import (
    IdentityEvidence,
    InMemoryTelemetryRecorder,
    Instrumentation,
    InstrumentationConfig,
    JourneyContext,
    TelemetryRecordKind,
    identity_evidence_scope,
    journey_scope,
)

from .conftest import NOW, make_provider, make_request, make_scope, make_state


class RecordingIdentityAuthorizer:
    """Capture the exact shared Identity authorization request."""

    def __init__(self, effect: DecisionEffect = DecisionEffect.ALLOW) -> None:
        self.effect = effect
        self.requests = []

    def authorize(self, request):
        self.requests.append(request)
        return AuthorizationDecision(effect=self.effect, reason="test-policy")


def _identity() -> IdentityContext:
    return IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key="principal:opaque",
            security_domain_id="security-domain:internal",
            tenant_id="tenant:tenant-a",
        ),
        agent=AgentIdentity(agent_id="agent:example", agent_version="v1"),
        workload=WorkloadIdentity(
            workload_id="workload:example",
            kind=WorkloadKind.LOCAL,
        ),
        job=JobIdentity(
            job_id="job:opaque",
            application_id="application:example",
            authority_id="authority:opaque",
            authority_version=7,
        ),
        request_id="request-opaque",
    )


def _rag_authorization_request() -> RAGAuthorizationRequest:
    return RAGAuthorizationRequest(
        action=RAGAction.RETRIEVE,
        requested_corpus_alias="policy",
        requested_purpose="support",
        effective_corpus_alias="policy",
        purpose="support",
        security_domain_ref="security-domain:internal",
        tenant_ref="tenant:tenant-a",
        principal_ref="principal:opaque",
        agent_ref="agent:example",
        workload_ref="workload:example",
        application_ref="application:example",
        application_job_ref="job:opaque",
        authority_ref="authority:opaque",
        authority_version=7,
    )


def _identity_service(authorizer) -> IdentityService:
    return IdentityService(
        mode=EnforcementMode.ENFORCE,
        authorizer=authorizer,
        audit_required=False,
    )


def test_identity_adapter_maps_exact_rag_boundary_and_fails_closed() -> None:
    authorizer = RecordingIdentityAuthorizer()
    identity = _identity()
    adapter = IdentityRAGAuthorizer(
        _identity_service(authorizer),
        identity_provider=lambda: identity,
    )

    allowed = adapter.authorize(_rag_authorization_request())

    assert allowed.allowed is True
    mapped = authorizer.requests[0]
    assert mapped.action == "knowledge.retrieve"
    assert mapped.resource == "knowledge:corpus/policy"
    assert mapped.resource_context.security_domain_id == "security-domain:internal"
    assert mapped.resource_context.tenant_id == "tenant:tenant-a"
    assert mapped.resource_context.attributes["purpose"] == "support"
    assert mapped.invocation_context.expected_resource_version == 7

    mismatched = _rag_authorization_request().model_copy(
        update={"tenant_ref": "tenant:other"}
    )
    denied = adapter.authorize(mismatched)
    assert denied.allowed is False
    assert len(authorizer.requests) == 1

    disabled = IdentityRAGAuthorizer(
        IdentityService(mode=EnforcementMode.DISABLED, audit_required=False),
        identity_provider=lambda: identity,
    )
    assert disabled.authorize(_rag_authorization_request()).allowed is False


def test_shared_cache_reauthorizes_each_read_and_write() -> None:
    state = make_state(content_cache_allowed=True)
    provider = make_provider(state)
    identity = _identity()
    cache_authorizations: list[str] = []
    cache_events = []
    factory = CacheKeyFactory(b"k" * 32)
    cache_integration = CacheIntegration(
        authorize=lambda action, _key, _evidence: cache_authorizations.append(action),
        evidence_provider=lambda: CacheEvidence(
            journey_id="journey:opaque",
            tenant_ref="tenant:tenant-a",
            principal_ref="principal:opaque",
            authority_ref="authority:opaque",
            authority_version=7,
        ),
        event_hook=cache_events.append,
    )
    service = compose_rag_service(
        lifecycle=provider,
        retrieval=provider,
        capabilities=provider,
        documents=provider,
        identity_service=_identity_service(RecordingIdentityAuthorizer()),
        identity_provider=lambda: identity,
        governance=RAGGovernance(clock=lambda: NOW),
        cache_backend=InMemoryCacheBackend(),
        cache_key_factory=factory,
        cache_scope_provider=lambda: scope_from_identity(
            identity,
            factory,
            namespace="rag-retrieval",
        ),
        cache_integration=cache_integration,
    )

    first = service.retrieve(make_request(), make_scope())
    second = service.retrieve(make_request(), make_scope())

    assert first.evidence_set.cache_hit is False
    assert second.evidence_set.cache_hit is True
    assert cache_authorizations == ["cache:read", "cache:write", "cache:read"]
    assert provider.retrieval_calls == 1
    assert {event.outcome.cache_class.value for event in cache_events} == {"retrieval"}


def test_context_adapter_preserves_citations_and_compiles_bounded_evidence() -> None:
    provider = make_provider()
    service = compose_rag_service(
        lifecycle=provider,
        retrieval=provider,
        capabilities=provider,
        documents=provider,
        identity_service=_identity_service(RecordingIdentityAuthorizer()),
        identity_provider=_identity,
        governance=RAGGovernance(clock=lambda: NOW),
    )
    evidence_set = service.retrieve(make_request(), make_scope()).evidence_set

    fragments = evidence_set_to_context_fragments(
        evidence_set,
        limits=RAGContextLimits(
            max_items=1,
            max_item_characters=32,
            max_total_characters=32,
        ),
    )

    assert len(fragments) == 1
    assert fragments[0].content["citation"]["citation_ref"].startswith("rag_cit_")
    assert fragments[0].content["citation"]["verified"] is True
    assert fragments[0].metadata["truncated"] is True
    assert fragments[0].content_reference is None
    assert fragments[0].instruction_authority.value == "data"

    plan = ContextCompilationPlan(
        plan_id="rag-prompt-context",
        manifest=DelegationManifest(
            manifest_id="rag-prompt-context-v1",
            destination=ContextDestination(
                component="prompt",
                purpose="answer-with-citations",
                allowed_slots=("knowledge",),
                minimum_trust=ContextTrustLevel.AUTHENTICATED,
                max_serialized_bytes=4_096,
                max_estimated_tokens=1_024,
                max_fragments=2,
            ),
            allowed_source_kinds=frozenset({ContextSourceKind.TOOL}),
            require_authorization=False,
        ),
    )
    compiled = compile_evidence_context(
        evidence_set,
        compiler=ContextCompiler(),
        plan=plan,
        limits=RAGContextLimits(
            max_items=1,
            max_item_characters=32,
            max_total_characters=32,
        ),
    )
    section = compiled.section("knowledge")
    assert section is not None
    assert "rag_cit_" in section.text
    assert "seven years" not in section.text


def test_observability_is_content_free_and_carries_journey_identity() -> None:
    provider = make_provider()
    authorizer = RecordingIdentityAuthorizer()
    recorder = InMemoryTelemetryRecorder()
    instrumentation_instance = Instrumentation(
        InstrumentationConfig(scope_name="test.rag"),
        recorder=recorder,
    )
    service = compose_rag_service(
        lifecycle=provider,
        retrieval=provider,
        capabilities=provider,
        documents=provider,
        identity_service=_identity_service(authorizer),
        identity_provider=_identity,
        governance=RAGGovernance(clock=lambda: NOW),
        instrumentation_instance=instrumentation_instance,
    )
    secret_query = "retention policy private query"
    identity_evidence = IdentityEvidence(
        principal_ref="principal:opaque",
        tenant_ref="tenant:tenant-a",
        agent_ref="agent:example",
        workload_ref="workload:example",
        authority_ref="authority:opaque",
        authority_version=7,
    )
    journey = JourneyContext(
        journey_id="journey:opaque",
        application_ref="application:example",
    )

    with identity_evidence_scope(identity_evidence), journey_scope(journey):
        service.retrieve(
            RAGToolRequest(
                query=secret_query,
                requested_corpus_alias="policy",
                requested_purpose="support",
                requested_results=3,
            ),
            make_scope(),
        )

    spans = recorder.by_kind(TelemetryRecordKind.SPAN)
    events = recorder.by_kind(TelemetryRecordKind.EVENT)
    assert spans and events
    assert spans[0].attributes["agentic.journey.id"] == "journey:opaque"
    assert spans[0].attributes["agentic.identity.principal.ref"] == "principal:opaque"
    serialized = repr(recorder.records)
    assert secret_query not in serialized
    assert "seven years" not in serialized
    assert "rag.evidence.count" in serialized


def test_instrumented_wrapper_preserves_fail_closed_authorization() -> None:
    provider = make_provider()
    service = compose_rag_service(
        lifecycle=provider,
        retrieval=provider,
        capabilities=provider,
        identity_service=_identity_service(
            RecordingIdentityAuthorizer(DecisionEffect.DENY)
        ),
        identity_provider=_identity,
        governance=RAGGovernance(clock=lambda: NOW),
    )

    with pytest.raises(RAGAuthorizationError):
        service.retrieve(make_request(), make_scope())
    assert provider.retrieval_calls == 0


def test_integration_modules_are_provider_neutral() -> None:
    import ast
    from pathlib import Path

    root = (
        Path(__file__).resolve().parents[3]
        / "sdk"
        / "runtime"
        / "src"
        / "agentic_harness"
        / "execution"
        / "rag"
        / "integrations"
    )
    imported_roots: set[str] = set()
    for source in root.glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported_roots.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported_roots.add(node.module.partition(".")[0])
    assert not (imported_roots & {"boto3", "botocore"})
