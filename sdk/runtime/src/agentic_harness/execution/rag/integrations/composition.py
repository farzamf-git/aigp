"""Composition helpers for a governed, provider-neutral RAG service."""

from __future__ import annotations

from agentic_harness.execution.cache import (
    CacheBackend,
    CacheIntegration,
    CacheKeyFactory,
)
from agentic_harness.execution.rag.governance import RAGGovernance
from agentic_harness.execution.rag.integrations.cache import (
    HarnessRetrievalCache,
    ScopeProvider,
)
from agentic_harness.execution.rag.integrations.identity import (
    IdentityProvider,
    IdentityRAGAuthorizer,
)
from agentic_harness.execution.rag.integrations.observability import (
    InstrumentedRAGService,
)
from agentic_harness.execution.rag.providers import (
    CorpusLifecyclePort,
    DocumentContentPort,
    ProviderCapabilitiesPort,
    RetrievalPort,
)
from agentic_harness.execution.rag.service import RAGService
from agentic_harness.shared.identity import IdentityService
from agentic_harness.shared.observability import Instrumentation


def compose_rag_service(
    *,
    lifecycle: CorpusLifecyclePort,
    retrieval: RetrievalPort,
    capabilities: ProviderCapabilitiesPort,
    identity_service: IdentityService,
    documents: DocumentContentPort | None = None,
    governance: RAGGovernance | None = None,
    identity_provider: IdentityProvider | None = None,
    instrumentation_instance: Instrumentation | None = None,
    cache_backend: CacheBackend | None = None,
    cache_key_factory: CacheKeyFactory | None = None,
    cache_scope_provider: ScopeProvider | None = None,
    cache_integration: CacheIntegration | None = None,
) -> InstrumentedRAGService:
    """Compose Identity, Cache, Observability, and the provider-neutral core.

    Cache adoption is all-or-nothing: a backend is enabled only with an opaque
    key factory, private scope provider, and the shared authorization/evidence/
    telemetry integration. Partial cache wiring fails during composition.
    """

    cache_parts = (
        cache_backend,
        cache_key_factory,
        cache_scope_provider,
        cache_integration,
    )
    if any(part is not None for part in cache_parts) and not all(
        part is not None for part in cache_parts
    ):
        raise ValueError(
            "RAG cache requires backend, key factory, scope provider, and integration"
        )
    cache = None
    if cache_backend is not None:
        cache = HarnessRetrievalCache(
            cache_backend,
            key_factory=cache_key_factory,
            scope_provider=cache_scope_provider,
            integration=cache_integration,
        )
    service = RAGService(
        lifecycle=lifecycle,
        retrieval=retrieval,
        capabilities=capabilities,
        authorizer=IdentityRAGAuthorizer(
            identity_service,
            identity_provider=identity_provider,
        ),
        governance=governance,
        cache=cache,
        documents=documents,
    )
    return InstrumentedRAGService(
        service,
        instrumentation_instance=instrumentation_instance,
    )


__all__ = ["compose_rag_service"]
