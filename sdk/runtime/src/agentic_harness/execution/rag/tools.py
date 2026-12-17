"""Canonical knowledge-tool executor over the provider-neutral RAG service."""

from __future__ import annotations

from agentic_harness.execution.rag.contracts import (
    DocumentContentRequest,
    DocumentContentResult,
    RAGFailure,
    RAGFailureCode,
    RAGInvocationContext,
    RAGToolRequest,
    RAGToolResult,
    RAGValidationError,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.providers import TrustedScopeResolver
from agentic_harness.execution.rag.service import RAGService


class KnowledgeToolExecutor:
    """Resolve trusted scope and execute canonical RAG operations."""

    def __init__(self, service: RAGService, scope_resolver: TrustedScopeResolver) -> None:
        self._service = service
        self._scope_resolver = scope_resolver

    def retrieve(
        self,
        request: RAGToolRequest,
        invocation: RAGInvocationContext,
    ) -> RAGToolResult:
        """Execute ``knowledge.retrieve@v1`` using host-verified scope."""

        scope = self._scope_resolver.resolve_retrieval(request, invocation)
        _validate_scope_binding(scope, invocation)
        return self._service.retrieve(request, scope)

    def get_document_content(
        self,
        request: DocumentContentRequest,
        invocation: RAGInvocationContext,
    ) -> DocumentContentResult:
        """Execute a distinct, freshly authorized source-content read."""

        scope = self._scope_resolver.resolve_document(request, invocation)
        _validate_scope_binding(scope, invocation)
        return self._service.get_document_content(request, scope)


def _validate_scope_binding(
    scope: TrustedRetrievalScope,
    invocation: RAGInvocationContext,
) -> None:
    """Reject a scope that was resolved for a different verified invocation."""

    expected = (
        invocation.principal_ref,
        invocation.authority_ref,
        invocation.authority_version,
        invocation.application_ref,
        invocation.application_job_ref,
        invocation.agent_ref,
        invocation.workload_ref,
    )
    actual = (
        scope.principal_ref,
        scope.authority_ref,
        scope.authority_version,
        scope.application_ref,
        scope.application_job_ref,
        scope.agent_ref,
        scope.workload_ref,
    )
    if actual != expected:
        raise RAGValidationError(
            RAGFailure(
                code=RAGFailureCode.AUTHORIZATION_DENIED,
                stage="scope_binding",
            )
        )


__all__ = ["KnowledgeToolExecutor"]
