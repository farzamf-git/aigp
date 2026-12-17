"""Focused conformance tests for the Bedrock Managed KB provider."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from agentic_harness.execution.rag import (
    CorpusClassification,
    CorpusDefinition,
    CorpusRef,
    CorpusRevision,
    CorpusState,
    DeterministicLocalRAGProvider,
    FilterOperator,
    ProviderCapabilitiesPort,
    ProviderRetrievalRequest,
    RAGAuthorizationDecision,
    RAGProviderError,
    RAGService,
    RAGToolRequest,
    RetrievalPort,
    RetrievalStrategy,
    RevisionStatus,
    TenancyProfile,
    TrustedFilter,
    TrustedRetrievalScope,
)
from agentic_harness.execution.rag.providers.bedrock_managed import (
    BedrockManagedKnowledgeBaseAdapter,
    BedrockManagedKnowledgeBaseConfig,
    ManagedKnowledgeBaseGatewayBinding,
    ManagedRerankingMode,
)

TARGET = "gateway-target:managed-kb"
KB_ID = "ABCDEFGHIJ"


class StubBedrockClient:
    def __init__(self, response: dict | None = None, error: BaseException | None = None) -> None:
        self.response = response or {}
        self.error = error
        self.calls: list[dict] = []

    def retrieve(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class AllowAuthorizer:
    def authorize(self, request):
        return RAGAuthorizationDecision(
            allowed=True,
            decision_ref="decision:allow",
            authority_ref=request.authority_ref,
            authority_version=request.authority_version,
            policy_version="policy-v1",
        )


def _scope(*, strategy: RetrievalStrategy = RetrievalStrategy.RETRIEVE):
    return TrustedRetrievalScope(
        security_domain_ref="domain:internal",
        tenant_ref="tenant-a",
        principal_ref="principal:opaque",
        authority_ref="authority:current",
        authority_version=1,
        application_ref="application:example",
        application_job_ref="job:example",
        agent_ref="agent:example",
        workload_ref="workload:example",
        permitted_corpora=("policy",),
        mandatory_filters=(
            TrustedFilter(
                key="tenant",
                operator=FilterOperator.EQUALS,
                value="tenant-a",
            ),
            TrustedFilter(
                key="groups",
                operator=FilterOperator.CONTAINS,
                value="underwriters",
            ),
        ),
        effective_corpus_alias="policy",
        effective_purpose="decision_support",
        effective_strategy=strategy,
        max_results=5,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def _config(
    *,
    reranking_mode: ManagedRerankingMode = ManagedRerankingMode.NONE,
):
    return BedrockManagedKnowledgeBaseConfig(
        knowledge_base_id=KB_ID,
        provider_target_ref=TARGET,
        region="us-west-2",
        maximum_results=5,
        reranking_mode=reranking_mode,
    )


def _provider_response() -> dict:
    return {
        "retrievalResults": [
            {
                "content": {"type": "TEXT", "text": "The governed policy applies."},
                "documentId": "document-1",
                "location": {
                    "type": "S3",
                    "s3Location": {"uri": "s3://example/published/policy.pdf"},
                },
                "metadata": {
                    "tenant": "tenant-a",
                    "groups": ["underwriters"],
                    "source_revision_ref": "version-1",
                    "page": 3,
                    "title": "Policy handbook",
                },
                "score": 0.91,
            }
        ],
        "ResponseMetadata": {"RequestId": "aws-request-123"},
    }


def test_adapter_satisfies_provider_neutral_ports_and_uses_trusted_scope() -> None:
    client = StubBedrockClient(_provider_response())
    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(),
        client=client,
        user_context_resolver=lambda scope: f"{scope.tenant_ref}@example.test",
    )
    scope = _scope()
    request = ProviderRetrievalRequest(
        query="Which policy applies?",
        corpus_alias="policy",
        revision_id="revision-1",
        strategy=RetrievalStrategy.RETRIEVE,
        max_results=3,
        mandatory_filters=scope.mandatory_filters,
    )

    assert isinstance(adapter, RetrievalPort)
    assert isinstance(adapter, ProviderCapabilitiesPort)

    result = adapter.retrieve(request, scope)

    assert result.provider_target_ref == TARGET
    assert result.corpus_alias == "policy"
    assert result.revision_id == "revision-1"
    assert result.provider_request_ref == "aws-request-123"
    assert result.items[0].source_ref == "document-1"
    assert result.items[0].source_revision_ref == "version-1"
    assert result.items[0].page == 3
    assert result.items[0].content_text == "The governed policy applies."
    call = client.calls[0]
    assert call["knowledgeBaseId"] == KB_ID
    assert call["userContext"] == {"userId": "tenant-a@example.test"}
    assert call["retrievalConfiguration"] == {
        "managedSearchConfiguration": {
            "numberOfResults": 3,
            "rerankingModelType": "NONE",
            "filter": {
                "andAll": [
                    {"equals": {"key": "tenant", "value": "tenant-a"}},
                    {
                        "listContains": {
                            "key": "groups",
                            "value": "underwriters",
                        }
                    },
                ]
            },
        }
    }
    assert "generateResponse" not in call


def test_retrieve_rerank_uses_managed_reranking_only_when_enabled() -> None:
    scope = _scope(strategy=RetrievalStrategy.RETRIEVE_RERANK)
    request = ProviderRetrievalRequest(
        query="Which policy applies?",
        corpus_alias="policy",
        revision_id="revision-1",
        strategy=RetrievalStrategy.RETRIEVE_RERANK,
        max_results=2,
        mandatory_filters=scope.mandatory_filters,
    )
    client = StubBedrockClient(_provider_response())
    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(reranking_mode=ManagedRerankingMode.MANAGED),
        client=client,
        user_context_resolver=lambda _scope: "user@example.test",
    )

    result = adapter.retrieve(request, scope)

    assert result.items[0].reranking_applied is True
    assert result.items[0].rerank_score == 0.91
    assert (
        client.calls[0]["retrievalConfiguration"]["managedSearchConfiguration"][
            "rerankingModelType"
        ]
        == "MANAGED"
    )


def test_provider_error_is_core_failure_without_provider_message() -> None:
    secret = "query text must never appear in the exception"
    error = RuntimeError(secret)
    error.response = {
        "Error": {"Code": "ThrottlingException", "Message": secret},
        "ResponseMetadata": {"RequestId": "request-safe"},
    }
    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(),
        client=StubBedrockClient(error=error),
        user_context_resolver=lambda _scope: "user@example.test",
    )
    scope = _scope()
    request = ProviderRetrievalRequest(
        query="sensitive query",
        corpus_alias="policy",
        revision_id="revision-1",
        strategy=RetrievalStrategy.RETRIEVE,
        max_results=1,
        mandatory_filters=scope.mandatory_filters,
    )

    with pytest.raises(RAGProviderError) as raised:
        adapter.retrieve(request, scope)

    assert raised.value.failure.retryable is True
    assert raised.value.failure.provider_error_type == "ThrottlingException"
    assert secret not in str(raised.value)
    assert "sensitive query" not in str(raised.value)
    assert raised.value.provider_request_ref == "request-safe"


def test_gateway_binding_hides_all_security_parameters_and_retrieve_is_only_tool() -> None:
    binding = ManagedKnowledgeBaseGatewayBinding(
        connector_id="managed-kb-connector",
        connector_version="1.0.0",
        configuration_name="Retrieve",
        target_name="KnowledgeTarget",
        provider=_config(),
        number_of_results=5,
    )

    request = binding.create_target_request(gateway_identifier="gateway-1")

    connector = request["targetConfiguration"]["mcp"]["connector"]
    assert connector["enabled"] == ["Retrieve"]
    configuration = connector["configurations"][0]
    assert configuration["parameterValues"]["knowledgeBaseId"] == KB_ID
    visibility = {
        override["path"]: override["visible"]
        for override in configuration["parameterOverrides"]
    }
    assert visibility["$.retrievalQuery.text"] is True
    assert visibility["$.userContext"] is True
    assert "$.knowledgeBaseId" not in visibility
    assert "$.retrievalConfiguration" not in visibility
    assert "AgenticRetrieveStream" not in str(request)


def test_gateway_binding_rejects_non_semantic_connector_version() -> None:
    with pytest.raises(ValueError, match="MAJOR.MINOR.PATCH"):
        ManagedKnowledgeBaseGatewayBinding(
            connector_id="bedrock-knowledge-bases",
            connector_version="1",
            configuration_name="Retrieve",
            target_name="KnowledgeTarget",
            provider=_config(),
            number_of_results=5,
        )


def test_provider_neutral_service_releases_bedrock_evidence_end_to_end() -> None:
    now = datetime.now(UTC)
    state = CorpusState(
        definition=CorpusDefinition(
            ref=CorpusRef(alias="policy"),
            owner_ref="owner:example",
            classification=CorpusClassification.INTERNAL,
            tenancy_profile=TenancyProfile.METADATA_PARTITIONED,
            allowed_purposes=("decision_support",),
            required_capabilities=frozenset(
                {"metadata_prefiltering", "document_acl_prefiltering"}
            ),
            required_filter_keys=frozenset({"tenant"}),
            max_results=5,
        ),
        active_revision=CorpusRevision(
            corpus=CorpusRef(alias="policy"),
            revision_id="revision-1",
            manifest_digest="0" * 64,
            provider_target_ref=TARGET,
            provider_capability_snapshot=frozenset(
                {"metadata_prefiltering", "document_acl_prefiltering"}
            ),
            metadata_schema_version="1",
            acl_schema_version="1",
            status=RevisionStatus.ACTIVE,
            created_at=now,
            activated_at=now,
        ),
    )
    lifecycle = DeterministicLocalRAGProvider((state,), ())
    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(),
        client=StubBedrockClient(_provider_response()),
        user_context_resolver=lambda _scope: "user@example.test",
    )
    service = RAGService(
        lifecycle=lifecycle,
        retrieval=adapter,
        capabilities=adapter,
        authorizer=AllowAuthorizer(),
    )

    result = service.retrieve(
        RAGToolRequest(
            query="Which policy applies?",
            requested_corpus_alias="policy",
            requested_purpose="decision_support",
        ),
        _scope(),
    )

    assert result.evidence_set.abstention is None
    assert result.evidence_set.items[0].content.parts[0].text == (
        "The governed policy applies."
    )
    assert result.evidence_set.items[0].citation.page == 3
    assert result.evidence_set.items[0].evidence.provider_target_ref == TARGET


def test_injected_client_factory_receives_bounded_adaptive_config() -> None:
    captured = {}

    def factory(region: str, config: object):
        captured["region"] = region
        captured["config"] = config
        return StubBedrockClient(_provider_response())

    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(),
        client_factory=factory,
        user_context_resolver=lambda _scope: "user@example.test",
    )
    scope = _scope()
    adapter.retrieve(
        ProviderRetrievalRequest(
            query="Which policy applies?",
            corpus_alias="policy",
            revision_id="revision-1",
            strategy=RetrievalStrategy.RETRIEVE,
            max_results=1,
            mandatory_filters=scope.mandatory_filters,
        ),
        scope,
    )

    assert captured["region"] == "us-west-2"
    config = captured["config"]
    assert config.retries == {"total_max_attempts": 4, "mode": "adaptive"}
    assert config.connect_timeout == 5
    assert config.read_timeout == 20
    assert config.user_agent_appid == "aigp-rag/bedrock-managed-v1"


def test_caller_cannot_replace_trusted_filters() -> None:
    scope = _scope()
    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(),
        client=StubBedrockClient(_provider_response()),
        user_context_resolver=lambda _scope: "user@example.test",
    )
    request = ProviderRetrievalRequest(
        query="Which policy applies?",
        corpus_alias="policy",
        revision_id="revision-1",
        strategy=RetrievalStrategy.RETRIEVE,
        max_results=1,
        mandatory_filters=(
            TrustedFilter(
                key="tenant",
                operator=FilterOperator.EQUALS,
                value="another-tenant",
            ),
        ),
    )

    with pytest.raises(RAGProviderError):
        adapter.retrieve(request, scope)


def test_capabilities_are_truthful_for_release_one() -> None:
    adapter = BedrockManagedKnowledgeBaseAdapter(
        _config(),
        client=SimpleNamespace(),
    )

    capabilities = adapter.capabilities()

    assert capabilities.semantic_search is True
    assert capabilities.metadata_prefiltering is True
    assert capabilities.document_acl_prefiltering is True
    assert capabilities.agentic_multi_hop is False
    assert capabilities.streaming is False
    assert capabilities.provider_generation is False
    assert capabilities.multimodal_retrieval is False
