"""Cross-capability adapters for the provider-neutral RAG capability."""

from agentic_harness.execution.rag.integrations.cache import (
    HarnessRetrievalCache,
    ScopeProvider,
)
from agentic_harness.execution.rag.integrations.composition import compose_rag_service
from agentic_harness.execution.rag.integrations.context import (
    RAGContextLimits,
    compile_evidence_context,
    evidence_set_to_context_fragments,
)
from agentic_harness.execution.rag.integrations.context_sources import (
    RAGAuthorityMatcher,
    RAGContextQuerySource,
    RAGEvidenceRetriever,
)
from agentic_harness.execution.rag.integrations.identity import (
    IdentityProvider,
    IdentityRAGAuthorizer,
)
from agentic_harness.execution.rag.integrations.observability import (
    InstrumentedRAGService,
    RAGOperations,
    rag_instrumentation,
)

__all__ = [
    "HarnessRetrievalCache",
    "IdentityProvider",
    "IdentityRAGAuthorizer",
    "InstrumentedRAGService",
    "RAGContextLimits",
    "RAGAuthorityMatcher",
    "RAGContextQuerySource",
    "RAGEvidenceRetriever",
    "RAGOperations",
    "ScopeProvider",
    "compile_evidence_context",
    "compose_rag_service",
    "evidence_set_to_context_fragments",
    "rag_instrumentation",
]
