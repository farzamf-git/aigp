"""Shared deterministic fixtures for provider-neutral RAG tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.execution.rag import (
    CorpusClassification,
    CorpusDefinition,
    CorpusRef,
    CorpusRevision,
    CorpusState,
    DeterministicLocalRAGProvider,
    FilterOperator,
    LocalDocument,
    RAGAuthorizationDecision,
    RAGAuthorizationRequest,
    RAGInvocationContext,
    RAGService,
    RAGToolRequest,
    RetrievalStrategy,
    RevisionStatus,
    TenancyProfile,
    TrustedFilter,
    TrustedRetrievalScope,
)

NOW = datetime(2026, 10, 8, 1, 0, tzinfo=UTC)


class RecordingAuthorizer:
    """Deterministic allow/deny authorizer with content-free call evidence."""

    def __init__(self, *, allowed: bool = True, events: list[str] | None = None) -> None:
        self.allowed = allowed
        self.calls: list[RAGAuthorizationRequest] = []
        self.events = events

    def authorize(self, request: RAGAuthorizationRequest) -> RAGAuthorizationDecision:
        self.calls.append(request)
        if self.events is not None:
            self.events.append("authorize")
        return RAGAuthorizationDecision(
            allowed=self.allowed,
            decision_ref=f"decision-{len(self.calls)}",
            authority_ref=request.authority_ref,
            authority_version=request.authority_version,
            policy_version="policy-v1",
        )


def make_state(
    *,
    content_cache_allowed: bool = False,
    minimum_score: float | None = 0.1,
    strategy: RetrievalStrategy = RetrievalStrategy.RETRIEVE,
    required_capabilities: frozenset[str] | None = None,
) -> CorpusState:
    capabilities = required_capabilities or frozenset(
        {"semantic_search", "metadata_prefiltering", "source_citations"}
    )
    ref = CorpusRef(alias="policy")
    return CorpusState(
        definition=CorpusDefinition(
            ref=ref,
            owner_ref="application:example",
            classification=CorpusClassification.INTERNAL,
            tenancy_profile=TenancyProfile.METADATA_PARTITIONED,
            allowed_purposes=("support",),
            required_capabilities=capabilities,
            required_filter_keys=frozenset({"tenant_id"}),
            default_strategy=strategy,
            max_results=5,
            minimum_score=minimum_score,
            content_cache_allowed=content_cache_allowed,
        ),
        active_revision=CorpusRevision(
            corpus=ref,
            revision_id="revision-1",
            manifest_digest="a" * 64,
            provider_target_ref="provider:local@v1",
            provider_capability_snapshot=capabilities | frozenset({"reranking"}),
            metadata_schema_version="metadata-v1",
            acl_schema_version="acl-v1",
            source_revision_refs=("source-revision-1",),
            status=RevisionStatus.ACTIVE,
            created_at=NOW - timedelta(days=1),
            activated_at=NOW,
        ),
    )


def make_scope(
    *,
    tenant_id: str = "tenant-a",
    strategy: RetrievalStrategy = RetrievalStrategy.RETRIEVE,
    expires_at: datetime | None = None,
) -> TrustedRetrievalScope:
    return TrustedRetrievalScope(
        security_domain_ref="security-domain:internal",
        tenant_ref=f"tenant:{tenant_id}",
        principal_ref="principal:opaque",
        authority_ref="authority:opaque",
        authority_version=7,
        application_ref="application:example",
        application_job_ref="job:opaque",
        agent_ref="agent:example",
        workload_ref="workload:example",
        permitted_corpora=("policy",),
        mandatory_filters=(
            TrustedFilter(
                key="tenant_id",
                operator=FilterOperator.EQUALS,
                value=tenant_id,
            ),
        ),
        effective_corpus_alias="policy",
        effective_purpose="support",
        effective_strategy=strategy,
        max_results=5,
        expires_at=expires_at or NOW + timedelta(minutes=10),
    )


def make_request(
    *,
    query: str = "retention policy",
    strategy: RetrievalStrategy = RetrievalStrategy.RETRIEVE,
) -> RAGToolRequest:
    return RAGToolRequest(
        query=query,
        requested_corpus_alias="policy",
        requested_purpose="support",
        requested_strategy=strategy,
        requested_results=3,
    )


def make_invocation() -> RAGInvocationContext:
    return RAGInvocationContext(
        journey_ref="journey:opaque",
        principal_ref="principal:opaque",
        authority_ref="authority:opaque",
        authority_version=7,
        application_ref="application:example",
        application_job_ref="job:opaque",
        agent_ref="agent:example",
        workload_ref="workload:example",
    )


def make_provider(state: CorpusState | None = None) -> DeterministicLocalRAGProvider:
    resolved = state or make_state()
    return DeterministicLocalRAGProvider(
        (resolved,),
        (
            LocalDocument(
                corpus_alias="policy",
                revision_id="revision-1",
                source_ref="source:retention",
                source_revision_ref="source-revision-1",
                chunk_ref="chunk-1",
                text="The retention policy requires records to be kept for seven years.",
                metadata={"tenant_id": "tenant-a", "status": "active"},
                page=2,
                display_label="Retention policy",
            ),
            LocalDocument(
                corpus_alias="policy",
                revision_id="revision-1",
                source_ref="source:other-tenant",
                source_revision_ref="source-revision-1",
                chunk_ref="chunk-2",
                text="A private retention policy for another tenant.",
                metadata={"tenant_id": "tenant-b", "status": "active"},
            ),
        ),
    )


def make_service(
    *,
    state: CorpusState | None = None,
    provider: DeterministicLocalRAGProvider | None = None,
    authorizer: RecordingAuthorizer | None = None,
    cache=None,
):
    resolved_provider = provider or make_provider(state)
    resolved_authorizer = authorizer or RecordingAuthorizer()
    return (
        RAGService(
            lifecycle=resolved_provider,
            retrieval=resolved_provider,
            capabilities=resolved_provider,
            authorizer=resolved_authorizer,
            cache=cache,
            documents=resolved_provider,
        ),
        resolved_provider,
        resolved_authorizer,
    )


@pytest.fixture
def clock(monkeypatch):
    """Keep governance time deterministic."""

    from agentic_harness.execution.rag import governance

    monkeypatch.setattr(governance, "datetime", _FixedDateTime)
    return NOW


class _FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is not None else NOW.replace(tzinfo=None)
