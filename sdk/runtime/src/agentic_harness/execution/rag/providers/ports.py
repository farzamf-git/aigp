"""Capability-specific dependency-inversion ports for RAG providers and hosts."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.execution.rag.contracts import (
    CorpusRef,
    CorpusRevision,
    CorpusState,
    DocumentContentRequest,
    IngestionRequest,
    IngestionRun,
    IngestionRunRef,
    ProviderDocumentRequest,
    ProviderDocumentResult,
    ProviderRetrievalRequest,
    ProviderRetrievalResult,
    RAGInvocationContext,
    RAGToolRequest,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.providers.capabilities import RAGProviderCapabilities


@runtime_checkable
class CorpusLifecyclePort(Protocol):
    """Resolve current corpus state and immutable revision history."""

    def describe(self, corpus: CorpusRef) -> CorpusState: ...

    def list_revisions(self, corpus: CorpusRef) -> tuple[CorpusRevision, ...]: ...


@runtime_checkable
class IngestionPort(Protocol):
    """Start and observe provider ingestion without exposing provider job types."""

    def start(self, request: IngestionRequest) -> IngestionRun: ...

    def status(self, run: IngestionRunRef) -> IngestionRun: ...

    def cancel(self, run: IngestionRunRef) -> IngestionRun: ...


@runtime_checkable
class RetrievalPort(Protocol):
    """Retrieve normalized candidates for an effective trusted request."""

    def retrieve(
        self,
        request: ProviderRetrievalRequest,
        scope: TrustedRetrievalScope,
    ) -> ProviderRetrievalResult: ...


@runtime_checkable
class DocumentContentPort(Protocol):
    """Read bounded source content after a separate fresh authorization."""

    def get_document_content(
        self,
        request: ProviderDocumentRequest,
        scope: TrustedRetrievalScope,
    ) -> ProviderDocumentResult: ...


@runtime_checkable
class ProviderHealthPort(Protocol):
    """Return a content-free provider readiness indication."""

    def healthy(self) -> bool: ...


@runtime_checkable
class ProviderCapabilitiesPort(Protocol):
    """Describe provider capabilities used during admission."""

    def capabilities(self) -> RAGProviderCapabilities: ...


@runtime_checkable
class RetrievalCachePort(Protocol):
    """Optional cache of normalized provider results."""

    def get(self, key: str) -> ProviderRetrievalResult | None: ...

    def put(self, key: str, result: ProviderRetrievalResult) -> None: ...


@runtime_checkable
class TrustedScopeResolver(Protocol):
    """Resolve effective scope from verified host identity and policy state."""

    def resolve_retrieval(
        self,
        request: RAGToolRequest,
        invocation: RAGInvocationContext,
    ) -> TrustedRetrievalScope: ...

    def resolve_document(
        self,
        request: DocumentContentRequest,
        invocation: RAGInvocationContext,
    ) -> TrustedRetrievalScope: ...


__all__ = [
    "CorpusLifecyclePort",
    "DocumentContentPort",
    "IngestionPort",
    "ProviderCapabilitiesPort",
    "ProviderHealthPort",
    "RetrievalCachePort",
    "RetrievalPort",
    "TrustedScopeResolver",
]
