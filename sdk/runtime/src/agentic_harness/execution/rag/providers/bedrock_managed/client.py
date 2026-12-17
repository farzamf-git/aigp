"""Provider-neutral Retrieve adapter for Bedrock Managed Knowledge Bases."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from typing import Any

from agentic_harness.execution.rag.contracts import (
    FilterOperator,
    ProviderRetrievalRequest,
    ProviderRetrievalResult,
    ProviderRetrievedItem,
    RAGFailure,
    RAGFailureCode,
    RAGProviderError,
    RetrievalStrategy,
    TrustedFilter,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.providers import RAGProviderCapabilities
from agentic_harness.execution.rag.providers.bedrock_managed.errors import (
    malformed_response,
    provider_error,
)
from agentic_harness.execution.rag.providers.bedrock_managed.models import (
    BedrockManagedKnowledgeBaseConfig,
    ManagedRerankingMode,
    RawManagedRetrievalItem,
    UserContextResolver,
)
from agentic_harness.execution.rag.providers.bedrock_managed.normalization import (
    normalize_retrieve_response,
)

ClientFactory = Callable[[str, object], Any]

_FILTER_OPERATORS = {
    FilterOperator.EQUALS: "equals",
    FilterOperator.NOT_EQUALS: "notEquals",
    FilterOperator.IN: "in",
    FilterOperator.NOT_IN: "notIn",
    FilterOperator.CONTAINS: "listContains",
}
_SOURCE_REVISION_KEYS = (
    "source_revision_ref",
    "sourceRevisionRef",
    "x-amz-bedrock-kb-source-version",
    "x-amz-bedrock-kb-source-uri",
)
_PAGE_KEYS = ("page", "page_number", "x-amz-bedrock-kb-document-page-number")
_SECTION_KEYS = ("section", "section_title", "x-amz-bedrock-kb-section-title")
_LABEL_KEYS = ("display_label", "title", "document_title", "file_name")
_LOCALE_KEYS = ("locale", "language", "language_code")


class BedrockManagedKnowledgeBaseAdapter:
    """Implement the provider-neutral retrieval and capability ports.

    Provider ids, metadata filters, ACL user context, guardrails, and retry
    policy are supplied by immutable configuration or trusted server scope.
    The adapter invokes only the non-streaming ``Retrieve`` API in Release 1.
    """

    def __init__(
        self,
        config: BedrockManagedKnowledgeBaseConfig,
        *,
        client: Any | None = None,
        client_factory: ClientFactory | None = None,
        user_context_resolver: UserContextResolver | None = None,
    ) -> None:
        if client is not None and client_factory is not None:
            raise ValueError("provide client or client_factory, not both")
        self._config = config
        self._client = client
        self._client_factory = client_factory
        self._user_context_resolver = user_context_resolver

    def capabilities(self) -> RAGProviderCapabilities:
        """Describe the exact Release-1 provider/deployment capabilities."""

        return RAGProviderCapabilities(
            semantic_search=True,
            metadata_prefiltering=True,
            document_acl_prefiltering=self._config.require_user_context,
            realtime_acl_verification=False,
            reranking=self._config.reranking_mode is ManagedRerankingMode.MANAGED,
            incremental_ingestion=True,
            deletion_propagation=True,
            source_citations=True,
            customer_managed_encryption=self._config.customer_managed_encryption,
            native_gateway_connector=self._config.native_gateway_connector,
            request_interceptors=self._config.request_interceptors,
            response_interceptors=self._config.response_interceptors,
            supported_query_languages=("und",),
            supported_content_types=("text/plain", "text/tab-separated-values"),
            data_residency_regions=(self._config.region,),
            extensions=frozenset({"bedrock_managed_search", "retrieve_only_release_1"}),
        )

    def retrieve(
        self,
        request: ProviderRetrievalRequest,
        scope: TrustedRetrievalScope,
    ) -> ProviderRetrievalResult:
        """Retrieve bounded candidates using effective provider-neutral inputs."""

        self._validate_scope_binding(request, scope)
        if request.max_results > self._config.maximum_results:
            raise _invalid_request()
        reranking_mode = self._reranking_mode(request.strategy)
        managed_search: dict[str, Any] = {
            "numberOfResults": request.max_results,
            "rerankingModelType": reranking_mode.value,
        }
        filters = _trusted_filter_document(request.mandatory_filters)
        if filters is not None:
            managed_search["filter"] = filters
        params: dict[str, Any] = {
            "knowledgeBaseId": self._config.knowledge_base_id,
            "retrievalQuery": {"text": request.query, "type": "TEXT"},
            "retrievalConfiguration": {"managedSearchConfiguration": managed_search},
        }
        user_id = self._resolved_user_context(scope)
        if user_id is not None:
            params["userContext"] = {"userId": user_id}
        if self._config.guardrail_id:
            params["guardrailConfiguration"] = {
                "guardrailId": self._config.guardrail_id,
                "guardrailVersion": self._config.guardrail_version,
            }
        try:
            response = self._service_client().retrieve(**params)
        except RAGProviderError:
            raise
        except BaseException as error:
            raise provider_error("retrieval", error) from error
        if not isinstance(response, Mapping):
            raise malformed_response("retrieval")
        normalized = normalize_retrieve_response(
            response,
            max_results=request.max_results,
            max_content_characters=self._config.max_content_characters,
        )
        items = tuple(
            _provider_item(
                item,
                request=request,
                reranking_mode=reranking_mode,
                request_id=normalized.provider_request_id,
            )
            for item in normalized.items
        )
        return ProviderRetrievalResult(
            provider_target_ref=self._config.provider_target_ref,
            corpus_alias=request.corpus_alias,
            revision_id=request.revision_id,
            items=items,
            provider_request_ref=normalized.provider_request_id,
        )

    def _service_client(self) -> Any:
        if self._client is not None:
            return self._client
        config = _botocore_config(self._config)
        if self._client_factory is not None:
            self._client = self._client_factory(self._config.region, config)
        else:
            import boto3

            self._client = boto3.client(
                "bedrock-agent-runtime",
                region_name=self._config.region,
                config=config,
            )
        return self._client

    def _resolved_user_context(self, scope: TrustedRetrievalScope) -> str | None:
        user_id = self._user_context_resolver(scope) if self._user_context_resolver else None
        if user_id is not None:
            if not isinstance(user_id, str) or not user_id.strip() or len(user_id) > 2048:
                raise _invalid_request()
            return user_id
        if self._config.require_user_context:
            raise _invalid_request()
        return None

    def _reranking_mode(self, strategy: RetrievalStrategy) -> ManagedRerankingMode:
        if strategy is RetrievalStrategy.RETRIEVE:
            return ManagedRerankingMode.NONE
        if (
            strategy is RetrievalStrategy.RETRIEVE_RERANK
            and self._config.reranking_mode is ManagedRerankingMode.MANAGED
        ):
            return ManagedRerankingMode.MANAGED
        raise RAGProviderError(
            RAGFailure(
                code=RAGFailureCode.UNSUPPORTED_CAPABILITY,
                stage="retrieval",
                provider_error_type="UnsupportedRetrievalStrategy",
            )
        )

    @staticmethod
    def _validate_scope_binding(
        request: ProviderRetrievalRequest,
        scope: TrustedRetrievalScope,
    ) -> None:
        if (
            request.corpus_alias != scope.effective_corpus_alias
            or request.strategy is not scope.effective_strategy
            or request.mandatory_filters != scope.mandatory_filters
            or request.max_results > scope.max_results
        ):
            raise _invalid_request()


def _provider_item(
    item: RawManagedRetrievalItem,
    *,
    request: ProviderRetrievalRequest,
    reranking_mode: ManagedRerankingMode,
    request_id: str | None,
) -> ProviderRetrievedItem:
    if item.truncated:
        raise malformed_response("retrieval", request_id=request_id)
    metadata = dict(item.metadata)
    source_candidate = item.document_id or item.source_uri
    if not source_candidate:
        source_candidate = _stable_ref(
            "source",
            request.corpus_alias,
            request.revision_id,
            str(item.rank),
        )
    source_ref = _bounded_ref(str(source_candidate), "source")
    revision_candidate = _first_text(metadata, _SOURCE_REVISION_KEYS)
    source_revision_ref = _bounded_ref(
        revision_candidate
        or _stable_ref("revision", request.revision_id, source_ref),
        "revision",
        maximum=256,
    )
    chunk_ref = _bounded_ref(
        item.document_id
        or _stable_ref("chunk", request.revision_id, source_ref, str(item.rank)),
        "chunk",
        maximum=256,
    )
    media_type = (
        "text/tab-separated-values" if item.content_type == "ROW" else "text/plain"
    )
    score = item.score if item.score is not None else 0.0
    return ProviderRetrievedItem(
        source_ref=source_ref,
        source_revision_ref=source_revision_ref,
        chunk_ref=chunk_ref,
        content_text=item.content,
        metadata=metadata,
        score=score,
        provider_score=item.score,
        rerank_score=item.score if reranking_mode is ManagedRerankingMode.MANAGED else None,
        reranking_applied=reranking_mode is ManagedRerankingMode.MANAGED,
        locale=_first_text(metadata, _LOCALE_KEYS) or "und",
        media_type=media_type,
        page=_first_positive_int(metadata, _PAGE_KEYS),
        section=_bounded_optional(_first_text(metadata, _SECTION_KEYS), 256),
        display_label=_bounded_optional(_first_text(metadata, _LABEL_KEYS), 256),
    )


def _trusted_filter_document(filters: tuple[TrustedFilter, ...]) -> dict[str, Any] | None:
    documents = tuple(_trusted_filter(item) for item in filters)
    if not documents:
        return None
    if len(documents) == 1:
        return documents[0]
    return {"andAll": list(documents)}


def _trusted_filter(item: TrustedFilter) -> dict[str, Any]:
    operator = _FILTER_OPERATORS[item.operator]
    value: object = list(item.value) if isinstance(item.value, tuple) else item.value
    return {operator: {"key": item.key, "value": value}}


def _botocore_config(config: BedrockManagedKnowledgeBaseConfig) -> object:
    """Create botocore configuration lazily so the base SDK remains optional."""

    from botocore.config import Config

    return Config(
        retries={
            "total_max_attempts": config.total_max_attempts,
            "mode": "adaptive",
        },
        connect_timeout=config.connect_timeout_seconds,
        read_timeout=config.read_timeout_seconds,
        max_pool_connections=20,
        user_agent_appid="aigp-rag/bedrock-managed-v1",
    )


def _invalid_request() -> RAGProviderError:
    return RAGProviderError(
        RAGFailure(
            code=RAGFailureCode.INVALID_REQUEST,
            stage="retrieval",
            provider_error_type="ProviderRequestBinding",
        )
    )


def _stable_ref(prefix: str, *values: str) -> str:
    digest = hashlib.sha256("\x1f".join(values).encode()).hexdigest()[:32]
    return f"{prefix}:{digest}"


def _bounded_ref(value: str, prefix: str, *, maximum: int = 512) -> str:
    normalized = value.strip()
    if 0 < len(normalized) <= maximum:
        return normalized
    return _stable_ref(prefix, normalized)


def _first_text(metadata: Mapping[str, object], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _first_positive_int(metadata: Mapping[str, object], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        value = metadata.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        if isinstance(value, str) and value.isdigit() and int(value) > 0:
            return int(value)
    return None


def _bounded_optional(value: str | None, maximum: int) -> str | None:
    return value[:maximum] if value else None
