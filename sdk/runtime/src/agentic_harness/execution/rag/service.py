"""Provider-neutral governed retrieval and document-content services."""

from __future__ import annotations

import hashlib

from agentic_harness.execution.rag.contracts import (
    CorpusRef,
    DocumentContentRequest,
    DocumentContentResult,
    RAGError,
    RAGFailure,
    RAGFailureCode,
    RAGProviderError,
    RAGToolRequest,
    RAGToolResult,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.governance import RAGAuthorizer, RAGGovernance
from agentic_harness.execution.rag.providers import (
    CorpusLifecyclePort,
    DocumentContentPort,
    ProviderCapabilitiesPort,
    RetrievalCachePort,
    RetrievalPort,
)


class RAGService:
    """Retrieve evidence without allowing optimization to bypass authorization."""

    def __init__(
        self,
        *,
        lifecycle: CorpusLifecyclePort,
        retrieval: RetrievalPort,
        capabilities: ProviderCapabilitiesPort,
        authorizer: RAGAuthorizer,
        governance: RAGGovernance | None = None,
        cache: RetrievalCachePort | None = None,
        documents: DocumentContentPort | None = None,
    ) -> None:
        self._lifecycle = lifecycle
        self._retrieval = retrieval
        self._capabilities = capabilities
        self._authorizer = authorizer
        self._governance = governance or RAGGovernance()
        self._cache = cache
        self._documents = documents

    def retrieve(
        self,
        request: RAGToolRequest,
        scope: TrustedRetrievalScope,
    ) -> RAGToolResult:
        """Authorize, retrieve, validate, and release an evidence set."""

        decision = self._governance.authorize_retrieval(
            self._authorizer,
            request,
            scope,
        )
        state = self._describe(scope.effective_corpus_alias)
        prepared = self._governance.prepare_retrieval(
            request,
            scope,
            state,
            self._capabilities.capabilities(),
        )

        cache_hit = False
        result = None
        cache_key = _cache_key(prepared, scope)
        if state.definition.content_cache_allowed and self._cache is not None:
            try:
                result = self._cache.get(cache_key)
            except Exception:
                result = None
            cache_hit = result is not None

        provider_result = result is None
        if provider_result:
            try:
                result = self._retrieval.retrieve(prepared.provider_request, scope)
            except RAGError:
                raise
            except Exception as exc:
                raise RAGProviderError(
                    RAGFailure(
                        code=RAGFailureCode.PROVIDER_UNAVAILABLE,
                        stage="retrieval",
                        retryable=isinstance(exc, (TimeoutError, ConnectionError)),
                        provider_error_type=type(exc).__name__,
                    )
                ) from exc

        evidence_set = self._governance.release_evidence(
            prepared,
            result,
            scope,
            decision,
            cache_hit=cache_hit,
        )
        if (
            provider_result
            and state.definition.content_cache_allowed
            and self._cache is not None
        ):
            try:
                self._cache.put(cache_key, result)
            except Exception:
                pass
        return RAGToolResult(evidence_set=evidence_set)

    def get_document_content(
        self,
        request: DocumentContentRequest,
        scope: TrustedRetrievalScope,
    ) -> DocumentContentResult:
        """Read source content only after a new exact authorization decision."""

        if self._documents is None:
            raise RAGProviderError(
                RAGFailure(
                    code=RAGFailureCode.UNSUPPORTED_CAPABILITY,
                    stage="document",
                )
            )
        decision = self._governance.authorize_document(
            self._authorizer,
            request,
            scope,
        )
        state = self._describe(scope.effective_corpus_alias)
        provider_request = self._governance.prepare_document(request, scope, state)
        try:
            result = self._documents.get_document_content(provider_request, scope)
        except RAGError:
            raise
        except LookupError as exc:
            raise RAGProviderError(
                RAGFailure(
                    code=RAGFailureCode.DOCUMENT_NOT_FOUND,
                    stage="document",
                )
            ) from exc
        except Exception as exc:
            raise RAGProviderError(
                RAGFailure(
                    code=RAGFailureCode.PROVIDER_UNAVAILABLE,
                    stage="document",
                    retryable=isinstance(exc, (TimeoutError, ConnectionError)),
                    provider_error_type=type(exc).__name__,
                )
            ) from exc
        return self._governance.release_document(
            provider_request,
            result,
            scope,
            decision,
            state,
        )

    def _describe(self, alias: str):
        try:
            return self._lifecycle.describe(CorpusRef(alias=alias))
        except RAGError:
            raise
        except Exception as exc:
            raise RAGProviderError(
                RAGFailure(
                    code=RAGFailureCode.PROVIDER_UNAVAILABLE,
                    stage="corpus",
                    retryable=isinstance(exc, (TimeoutError, ConnectionError)),
                    provider_error_type=type(exc).__name__,
                )
            ) from exc


def _cache_key(prepared, scope: TrustedRetrievalScope) -> str:
    """Build an authorization- and revision-aware cache key."""

    query_digest = hashlib.sha256(prepared.provider_request.query.encode()).hexdigest()
    dimensions = (
        scope.security_domain_ref,
        scope.tenant_ref or "-",
        scope.principal_ref,
        scope.authority_ref,
        str(scope.authority_version),
        prepared.state.definition.ref.alias,
        prepared.state.active_revision.revision_id,
        prepared.state.active_revision.provider_target_ref,
        prepared.provider_request.strategy.value,
        prepared.filter_digest,
        query_digest,
    )
    return "rag:v1:" + hashlib.sha256("\x1f".join(dimensions).encode()).hexdigest()


__all__ = ["RAGService"]
