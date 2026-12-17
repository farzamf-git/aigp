"""Deterministic in-process RAG provider for local tests and development."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any

from pydantic import Field

from agentic_harness.execution.rag.contracts import (
    CorpusRef,
    CorpusRevision,
    CorpusState,
    IngestionRequest,
    IngestionRun,
    IngestionRunRef,
    IngestionStatus,
    ProviderDocumentRequest,
    ProviderDocumentResult,
    ProviderRetrievalRequest,
    ProviderRetrievalResult,
    ProviderRetrievedItem,
    RAGFailure,
    RAGFailureCode,
    RAGProviderError,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.filtering import filters_match
from agentic_harness.execution.rag.providers.capabilities import RAGProviderCapabilities
from agentic_harness.shared.contracts import ImmutableSchema

_TOKEN = re.compile(r"[A-Za-z0-9]+")


class LocalDocument(ImmutableSchema):
    """One deterministic local source chunk."""

    corpus_alias: str
    revision_id: str
    source_ref: str
    source_revision_ref: str
    chunk_ref: str
    text: str = Field(min_length=1, max_length=200_000, repr=False)
    metadata: dict[str, Any] = Field(default_factory=dict, repr=False)
    locale: str = "und"
    media_type: str = "text/plain"
    page: int | None = Field(default=None, ge=1)
    section: str | None = None
    display_label: str | None = None


class DeterministicLocalRAGProvider:
    """Predictable lexical provider implementing the Release-1 provider ports."""

    def __init__(
        self,
        states: tuple[CorpusState, ...],
        documents: tuple[LocalDocument, ...],
        *,
        fail_retrieval: bool = False,
    ) -> None:
        self._states = {state.definition.ref.alias: state for state in states}
        self._documents = documents
        self._fail_retrieval = fail_retrieval
        self._runs: dict[str, IngestionRun] = {}
        self.describe_calls = 0
        self.retrieval_calls = 0
        self.document_calls = 0

    def capabilities(self) -> RAGProviderCapabilities:
        return RAGProviderCapabilities(
            semantic_search=True,
            metadata_prefiltering=True,
            document_acl_prefiltering=True,
            reranking=True,
            incremental_ingestion=True,
            deletion_propagation=True,
            source_citations=True,
        )

    def healthy(self) -> bool:
        return not self._fail_retrieval

    def describe(self, corpus: CorpusRef) -> CorpusState:
        self.describe_calls += 1
        try:
            return self._states[corpus.alias]
        except KeyError as exc:
            raise RAGProviderError(
                RAGFailure(
                    code=RAGFailureCode.PROVIDER_MALFORMED_RESPONSE,
                    stage="corpus",
                )
            ) from exc

    def list_revisions(self, corpus: CorpusRef) -> tuple[CorpusRevision, ...]:
        return (self.describe(corpus).active_revision,)

    def start(self, request: IngestionRequest) -> IngestionRun:
        digest = hashlib.sha256(request.idempotency_key.encode()).hexdigest()[:24]
        ref = IngestionRunRef(run_ref=f"local-ingestion-{digest}")
        existing = self._runs.get(ref.run_ref)
        if existing is not None:
            return existing
        now = datetime.now(UTC)
        run = IngestionRun(
            ref=ref,
            corpus=request.corpus,
            revision_id=request.revision_id,
            status=IngestionStatus.COMPLETE,
            submitted_at=now,
            completed_at=now,
            expected_sources=len(request.manifest.sources),
            processed_sources=len(request.manifest.sources),
        )
        self._runs[ref.run_ref] = run
        return run

    def status(self, run: IngestionRunRef) -> IngestionRun:
        return self._runs[run.run_ref]

    def cancel(self, run: IngestionRunRef) -> IngestionRun:
        current = self._runs[run.run_ref]
        if current.status is IngestionStatus.COMPLETE:
            return current
        cancelled = current.model_copy(
            update={
                "status": IngestionStatus.CANCELLED,
                "completed_at": datetime.now(UTC),
            }
        )
        self._runs[run.run_ref] = cancelled
        return cancelled

    def retrieve(
        self,
        request: ProviderRetrievalRequest,
        scope: TrustedRetrievalScope,
    ) -> ProviderRetrievalResult:
        del scope
        self.retrieval_calls += 1
        if self._fail_retrieval:
            raise TimeoutError("injected local provider failure")
        query_tokens = _tokens(request.query)
        ranked: list[tuple[float, float | None, LocalDocument]] = []
        for document in self._documents:
            if (
                document.corpus_alias != request.corpus_alias
                or document.revision_id != request.revision_id
                or not filters_match(document.metadata, request.mandatory_filters)
            ):
                continue
            document_tokens = _tokens(document.text)
            score = (
                len(query_tokens & document_tokens) / len(query_tokens)
                if query_tokens
                else 0.0
            )
            rerank_score = None
            if request.strategy.value == "retrieve_rerank":
                phrase_bonus = 0.1 if request.query.lower() in document.text.lower() else 0.0
                rerank_score = min(1.0, score + phrase_bonus)
            ranked.append((score, rerank_score, document))
        ranked.sort(
            key=lambda pair: (
                -(pair[1] if pair[1] is not None else pair[0]),
                pair[2].source_ref,
                pair[2].chunk_ref,
            )
        )
        items = tuple(
            ProviderRetrievedItem(
                source_ref=document.source_ref,
                source_revision_ref=document.source_revision_ref,
                chunk_ref=document.chunk_ref,
                content_text=document.text,
                metadata=document.metadata,
                score=rerank_score if rerank_score is not None else score,
                provider_score=score,
                rerank_score=rerank_score,
                reranking_applied=rerank_score is not None,
                locale=document.locale,
                media_type=document.media_type,
                page=document.page,
                section=document.section,
                display_label=document.display_label,
            )
            for score, rerank_score, document in ranked[: request.max_results]
        )
        return ProviderRetrievalResult(
            provider_target_ref=self.describe(CorpusRef(alias=request.corpus_alias))
            .active_revision.provider_target_ref,
            corpus_alias=request.corpus_alias,
            revision_id=request.revision_id,
            items=items,
            provider_request_ref=hashlib.sha256(
                f"{request.corpus_alias}:{request.revision_id}:{request.query}".encode()
            ).hexdigest()[:24],
        )

    def get_document_content(
        self,
        request: ProviderDocumentRequest,
        scope: TrustedRetrievalScope,
    ) -> ProviderDocumentResult:
        del scope
        self.document_calls += 1
        for document in self._documents:
            if (
                document.corpus_alias == request.corpus_alias
                and document.revision_id == request.revision_id
                and document.source_ref == request.source_ref
                and filters_match(document.metadata, request.mandatory_filters)
            ):
                state = self.describe(CorpusRef(alias=request.corpus_alias))
                return ProviderDocumentResult(
                    provider_target_ref=state.active_revision.provider_target_ref,
                    corpus_alias=request.corpus_alias,
                    revision_id=request.revision_id,
                    source_ref=document.source_ref,
                    source_revision_ref=document.source_revision_ref,
                    content_text=document.text[: request.max_characters],
                    metadata=document.metadata,
                    media_type=document.media_type,
                    locale=document.locale,
                )
        raise LookupError("document not found")


class InMemoryRetrievalCache:
    """Small deterministic cache implementing the optional retrieval-cache port."""

    def __init__(self) -> None:
        self._values: dict[str, ProviderRetrievalResult] = {}
        self.get_calls = 0
        self.put_calls = 0

    def get(self, key: str) -> ProviderRetrievalResult | None:
        self.get_calls += 1
        return self._values.get(key)

    def put(self, key: str, result: ProviderRetrievalResult) -> None:
        self.put_calls += 1
        self._values[key] = result
def _tokens(value: str) -> frozenset[str]:
    return frozenset(token.lower() for token in _TOKEN.findall(value))


__all__ = [
    "DeterministicLocalRAGProvider",
    "InMemoryRetrievalCache",
    "LocalDocument",
]
