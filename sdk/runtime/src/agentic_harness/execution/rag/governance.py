"""Fail-closed Release-1 authorization, tenancy, and evidence governance."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.execution.rag.contracts import (
    Abstention,
    AbstentionCode,
    Citation,
    ContentPartKind,
    CorpusState,
    DocumentContentRequest,
    DocumentContentResult,
    EvidenceItem,
    EvidenceSet,
    ProviderDocumentRequest,
    ProviderDocumentResult,
    ProviderRetrievalRequest,
    ProviderRetrievalResult,
    RAGAuthorizationError,
    RAGFailure,
    RAGFailureCode,
    RAGToolRequest,
    RAGUnsupportedError,
    RAGValidationError,
    RetrievalStrategy,
    RetrievedContent,
    RetrievedContentPart,
    RetrievedEvidence,
    TenancyProfile,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.filtering import filters_match
from agentic_harness.execution.rag.providers import RAGProviderCapabilities
from agentic_harness.shared.contracts import ImmutableSchema


class RAGAction(StrEnum):
    """Exact operations understood by an injected authorization implementation."""

    RETRIEVE = "knowledge.retrieve"
    GET_DOCUMENT_CONTENT = "knowledge.get_document_content"


class RAGAuthorizationRequest(ImmutableSchema):
    """One exact authorization question at the RAG boundary."""

    action: RAGAction
    requested_corpus_alias: str
    requested_purpose: str
    effective_corpus_alias: str
    purpose: str
    source_ref: str | None = None
    citation_ref: str | None = None
    security_domain_ref: str
    tenant_ref: str | None = None
    principal_ref: str
    agent_ref: str
    workload_ref: str
    application_ref: str
    application_job_ref: str
    authority_ref: str
    authority_version: int = Field(ge=1)


class RAGAuthorizationDecision(ImmutableSchema):
    """Content-free authorization result used as durable evidence."""

    allowed: bool
    decision_ref: str = Field(min_length=1, max_length=256)
    authority_ref: str = Field(min_length=1, max_length=256)
    authority_version: int = Field(ge=1)
    policy_version: str | None = Field(default=None, max_length=128)


@runtime_checkable
class RAGAuthorizer(Protocol):
    """Authorize exact RAG operations without provider coupling."""

    def authorize(self, request: RAGAuthorizationRequest) -> RAGAuthorizationDecision: ...


class RAGLimits(ImmutableSchema):
    """Release-1 deterministic request and response bounds."""

    max_query_characters: int = Field(default=1_000, ge=1, le=100_000)
    max_results: int = Field(default=20, ge=1, le=100)
    max_item_characters: int = Field(default=32_000, ge=1, le=200_000)
    max_total_characters: int = Field(default=80_000, ge=1, le=1_000_000)


class PreparedRetrieval(ImmutableSchema):
    """Validated effective retrieval operation before authorization."""

    state: CorpusState
    provider_request: ProviderRetrievalRequest
    filter_digest: str


class RAGGovernance:
    """Applies deterministic Release-1 controls around provider retrieval."""

    def __init__(
        self,
        *,
        limits: RAGLimits | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.limits = limits or RAGLimits()
        self._clock = clock or (lambda: datetime.now(UTC))

    def prepare_retrieval(
        self,
        request: RAGToolRequest,
        scope: TrustedRetrievalScope,
        state: CorpusState,
        capabilities: RAGProviderCapabilities,
    ) -> PreparedRetrieval:
        """Validate scope, corpus, and capabilities before authorization."""

        self._validate_scope(scope)
        definition = state.definition
        revision = state.active_revision
        if len(request.query) > self.limits.max_query_characters:
            self._raise_validation(RAGFailureCode.INVALID_REQUEST, "request")
        if request.requested_strategy is RetrievalStrategy.AGENTIC:
            self._raise_unsupported("release")
        if scope.effective_strategy is RetrievalStrategy.AGENTIC:
            self._raise_unsupported("release")
        if request.requested_strategy is not scope.effective_strategy:
            self._raise_validation(RAGFailureCode.INVALID_REQUEST, "strategy")
        if request.requested_purpose != scope.effective_purpose:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "purpose")
        if definition.execution.streaming or definition.execution.provider_generation:
            self._raise_unsupported("release")
        if definition.ref.alias != scope.effective_corpus_alias:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "scope")
        if definition.ref.alias not in scope.permitted_corpora:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "scope")
        if scope.effective_purpose not in definition.allowed_purposes:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "purpose")
        filter_keys = {item.key for item in scope.mandatory_filters}
        if not definition.required_filter_keys.issubset(filter_keys):
            self._raise_validation(RAGFailureCode.TENANCY_VIOLATION, "scope")
        if (
            definition.tenancy_profile is TenancyProfile.METADATA_PARTITIONED
            and not scope.mandatory_filters
        ):
            self._raise_validation(RAGFailureCode.TENANCY_VIOLATION, "scope")
        enabled = capabilities.enabled_names()
        required = definition.required_capabilities
        if not required.issubset(enabled):
            self._raise_unsupported("capability")
        if not required.issubset(revision.provider_capability_snapshot):
            self._raise_unsupported("revision")
        if (
            scope.effective_strategy is RetrievalStrategy.RETRIEVE_RERANK
            and not capabilities.reranking
        ):
            self._raise_unsupported("capability")
        requested_results = request.requested_results or definition.max_results
        allowed_results = min(
            definition.max_results,
            scope.max_results,
            self.limits.max_results,
        )
        if requested_results > allowed_results:
            self._raise_validation(RAGFailureCode.INVALID_REQUEST, "request")
        return PreparedRetrieval(
            state=state,
            provider_request=ProviderRetrievalRequest(
                query=request.query,
                corpus_alias=definition.ref.alias,
                revision_id=revision.revision_id,
                strategy=scope.effective_strategy,
                max_results=requested_results,
                mandatory_filters=scope.mandatory_filters,
            ),
            filter_digest=trusted_filter_digest(scope),
        )

    def authorize_retrieval(
        self,
        authorizer: RAGAuthorizer,
        request: RAGToolRequest,
        scope: TrustedRetrievalScope,
    ) -> RAGAuthorizationDecision:
        """Authorize retrieval before any cache lookup or provider call."""

        self._validate_scope(scope)
        return self._require_allowed(
            authorizer.authorize(
                RAGAuthorizationRequest(
                    action=RAGAction.RETRIEVE,
                    requested_corpus_alias=request.requested_corpus_alias,
                    requested_purpose=request.requested_purpose,
                    effective_corpus_alias=scope.effective_corpus_alias,
                    purpose=scope.effective_purpose,
                    security_domain_ref=scope.security_domain_ref,
                    tenant_ref=scope.tenant_ref,
                    principal_ref=scope.principal_ref,
                    agent_ref=scope.agent_ref,
                    workload_ref=scope.workload_ref,
                    application_ref=scope.application_ref,
                    application_job_ref=scope.application_job_ref,
                    authority_ref=scope.authority_ref,
                    authority_version=scope.authority_version,
                )
            ),
            scope,
        )

    def authorize_document(
        self,
        authorizer: RAGAuthorizer,
        request: DocumentContentRequest,
        scope: TrustedRetrievalScope,
    ) -> RAGAuthorizationDecision:
        """Perform a fresh exact authorization for source-content access."""

        self._validate_scope(scope)
        if request.corpus_alias != scope.effective_corpus_alias:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "document")
        if request.purpose != scope.effective_purpose:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "document")
        return self._require_allowed(
            authorizer.authorize(
                RAGAuthorizationRequest(
                    action=RAGAction.GET_DOCUMENT_CONTENT,
                    requested_corpus_alias=request.corpus_alias,
                    requested_purpose=request.purpose,
                    effective_corpus_alias=scope.effective_corpus_alias,
                    purpose=scope.effective_purpose,
                    source_ref=request.source_ref,
                    citation_ref=request.citation_ref,
                    security_domain_ref=scope.security_domain_ref,
                    tenant_ref=scope.tenant_ref,
                    principal_ref=scope.principal_ref,
                    agent_ref=scope.agent_ref,
                    workload_ref=scope.workload_ref,
                    application_ref=scope.application_ref,
                    application_job_ref=scope.application_job_ref,
                    authority_ref=scope.authority_ref,
                    authority_version=scope.authority_version,
                )
            ),
            scope,
        )

    def release_evidence(
        self,
        prepared: PreparedRetrieval,
        result: ProviderRetrievalResult,
        scope: TrustedRetrievalScope,
        decision: RAGAuthorizationDecision,
        *,
        cache_hit: bool,
    ) -> EvidenceSet:
        """Validate all provider output and release only bounded evidence."""

        state = prepared.state
        revision = state.active_revision
        if (
            result.corpus_alias != state.definition.ref.alias
            or result.revision_id != revision.revision_id
            or result.provider_target_ref != revision.provider_target_ref
            or len(result.items) > prepared.provider_request.max_results
        ):
            self._raise_validation(RAGFailureCode.PROVIDER_MALFORMED_RESPONSE, "response")
        total_characters = 0
        eligible = []
        for item in result.items:
            if not filters_match(item.metadata, scope.mandatory_filters):
                self._raise_validation(RAGFailureCode.TENANCY_VIOLATION, "response")
            if len(item.content_text) > self.limits.max_item_characters:
                self._raise_validation(RAGFailureCode.PROVIDER_MALFORMED_RESPONSE, "response")
            total_characters += len(item.content_text)
            if total_characters > self.limits.max_total_characters:
                self._raise_validation(RAGFailureCode.PROVIDER_MALFORMED_RESPONSE, "response")
            if (
                state.definition.minimum_score is None
                or item.score >= state.definition.minimum_score
            ):
                eligible.append(item)
        abstention = None
        if not result.items:
            abstention = Abstention(
                code=AbstentionCode.NO_RESULTS,
                reason="No authorized evidence matched the request.",
            )
        elif not eligible:
            abstention = Abstention(
                code=AbstentionCode.INSUFFICIENT_RELEVANCE,
                reason="Retrieved evidence did not meet the configured relevance threshold.",
            )
        items = tuple(
            self._evidence_item(
                rank,
                item,
                prepared,
                decision,
                scope,
            )
            for rank, item in enumerate(eligible, start=1)
        )
        return EvidenceSet(
            corpus_alias=result.corpus_alias,
            revision_id=result.revision_id,
            strategy=prepared.provider_request.strategy,
            policy_decision_ref=decision.decision_ref,
            authority_ref=scope.authority_ref,
            authority_version=scope.authority_version,
            filter_digest=prepared.filter_digest,
            items=items,
            abstention=abstention,
            cache_hit=cache_hit,
        )

    def prepare_document(
        self,
        request: DocumentContentRequest,
        scope: TrustedRetrievalScope,
        state: CorpusState,
    ) -> ProviderDocumentRequest:
        """Build the bounded provider request after document authorization."""

        if state.definition.ref.alias != scope.effective_corpus_alias:
            self._raise_validation(RAGFailureCode.CORPUS_NOT_PERMITTED, "document")
        return ProviderDocumentRequest(
            corpus_alias=state.definition.ref.alias,
            revision_id=state.active_revision.revision_id,
            source_ref=request.source_ref,
            max_characters=request.max_characters,
            mandatory_filters=scope.mandatory_filters,
        )

    def release_document(
        self,
        request: ProviderDocumentRequest,
        result: ProviderDocumentResult,
        scope: TrustedRetrievalScope,
        decision: RAGAuthorizationDecision,
        state: CorpusState,
    ) -> DocumentContentResult:
        """Validate a document response and bind it to fresh decision evidence."""

        if (
            result.corpus_alias != request.corpus_alias
            or result.revision_id != request.revision_id
            or result.source_ref != request.source_ref
            or result.provider_target_ref != state.active_revision.provider_target_ref
            or not filters_match(result.metadata, scope.mandatory_filters)
        ):
            self._raise_validation(RAGFailureCode.TENANCY_VIOLATION, "document_response")
        if len(result.content_text) > request.max_characters:
            self._raise_validation(
                RAGFailureCode.PROVIDER_MALFORMED_RESPONSE,
                "document_response",
            )
        return DocumentContentResult(
            corpus_alias=result.corpus_alias,
            revision_id=result.revision_id,
            source_ref=result.source_ref,
            source_revision_ref=result.source_revision_ref,
            policy_decision_ref=decision.decision_ref,
            authority_ref=scope.authority_ref,
            authority_version=scope.authority_version,
            content=RetrievedContent(
                parts=(
                    RetrievedContentPart(
                        kind=ContentPartKind.TEXT,
                        text=result.content_text,
                    ),
                ),
                media_type=result.media_type,
                classification=state.definition.classification,
                locale=result.locale,
                ephemeral_source_handle=result.source_ref,
            ),
        )

    def _validate_scope(self, scope: TrustedRetrievalScope) -> None:
        now = self._clock()
        if now.tzinfo is None or scope.expires_at.tzinfo is None:
            self._raise_validation(RAGFailureCode.INVALID_REQUEST, "scope")
        if scope.expires_at <= now:
            self._raise_validation(RAGFailureCode.SCOPE_EXPIRED, "scope")

    def _require_allowed(
        self,
        decision: RAGAuthorizationDecision,
        scope: TrustedRetrievalScope,
    ) -> RAGAuthorizationDecision:
        if (
            not decision.allowed
            or decision.authority_ref != scope.authority_ref
            or decision.authority_version != scope.authority_version
        ):
            raise RAGAuthorizationError(
                RAGFailure(
                    code=RAGFailureCode.AUTHORIZATION_DENIED,
                    stage="authorization",
                )
            )
        return decision

    def _evidence_item(
        self,
        rank: int,
        item,
        prepared: PreparedRetrieval,
        decision: RAGAuthorizationDecision,
        scope: TrustedRetrievalScope,
    ) -> EvidenceItem:
        seed = (
            f"{prepared.state.definition.ref.alias}:{prepared.state.active_revision.revision_id}:"
            f"{item.source_ref}:{item.source_revision_ref}:{item.chunk_ref}"
        )
        evidence_ref = f"rag_evd_{hashlib.sha256(seed.encode()).hexdigest()[:24]}"
        citation_ref = f"rag_cit_{hashlib.sha256((seed + ':citation').encode()).hexdigest()[:24]}"
        return EvidenceItem(
            content=RetrievedContent(
                parts=(
                    RetrievedContentPart(
                        kind=ContentPartKind.TEXT,
                        text=item.content_text,
                    ),
                ),
                media_type=item.media_type,
                classification=prepared.state.definition.classification,
                locale=item.locale,
                ephemeral_source_handle=item.source_ref,
            ),
            evidence=RetrievedEvidence(
                evidence_ref=evidence_ref,
                corpus_alias=prepared.state.definition.ref.alias,
                revision_id=prepared.state.active_revision.revision_id,
                source_ref=item.source_ref,
                source_revision_ref=item.source_revision_ref,
                chunk_ref=item.chunk_ref,
                rank=rank,
                provider_score=item.provider_score,
                rerank_score=item.rerank_score,
                reranking_applied=item.reranking_applied,
                filter_digest=prepared.filter_digest,
                policy_decision_ref=decision.decision_ref,
                authority_ref=scope.authority_ref,
                authority_version=scope.authority_version,
                strategy=prepared.provider_request.strategy,
                provider_target_ref=prepared.state.active_revision.provider_target_ref,
            ),
            citation=Citation(
                citation_ref=citation_ref,
                evidence_ref=evidence_ref,
                corpus_alias=prepared.state.definition.ref.alias,
                revision_id=prepared.state.active_revision.revision_id,
                source_ref=item.source_ref,
                source_revision_ref=item.source_revision_ref,
                chunk_ref=item.chunk_ref,
                display_label=item.display_label or f"Source {rank}",
                page=item.page,
                section=item.section,
            ),
        )

    @staticmethod
    def _raise_validation(code: RAGFailureCode, stage: str) -> None:
        raise RAGValidationError(RAGFailure(code=code, stage=stage))

    @staticmethod
    def _raise_unsupported(stage: str) -> None:
        raise RAGUnsupportedError(
            RAGFailure(
                code=RAGFailureCode.UNSUPPORTED_CAPABILITY,
                stage=stage,
            )
        )


def trusted_filter_digest(scope: TrustedRetrievalScope) -> str:
    """Hash canonical trusted scope dimensions without storing query or content."""

    payload = {
        "security_domain_ref": scope.security_domain_ref,
        "tenant_ref": scope.tenant_ref,
        "filters": [
            {
                "key": item.key,
                "operator": item.operator.value,
                "value": item.value,
            }
            for item in scope.mandatory_filters
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


__all__ = [
    "PreparedRetrieval",
    "RAGAction",
    "RAGAuthorizationDecision",
    "RAGAuthorizationRequest",
    "RAGAuthorizer",
    "RAGGovernance",
    "RAGLimits",
    "trusted_filter_digest",
]
