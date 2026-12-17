"""Knowledge-tool execution and fresh document authorization."""

from __future__ import annotations

import pytest

from agentic_harness.execution.rag import (
    DocumentContentRequest,
    KnowledgeToolExecutor,
    RAGAuthorizationError,
    RAGFailureCode,
    RAGValidationError,
)

from .conftest import (
    RecordingAuthorizer,
    make_invocation,
    make_request,
    make_scope,
    make_service,
)


class FixedScopeResolver:
    def __init__(self, scope):
        self.scope = scope
        self.retrieval_calls = 0
        self.document_calls = 0

    def resolve_retrieval(self, request, invocation):
        del request, invocation
        self.retrieval_calls += 1
        return self.scope

    def resolve_document(self, request, invocation):
        del request, invocation
        self.document_calls += 1
        return self.scope


def test_executor_uses_resolved_scope_and_returns_canonical_operation(clock) -> None:
    service, _, _ = make_service()
    resolver = FixedScopeResolver(make_scope())
    result = KnowledgeToolExecutor(service, resolver).retrieve(make_request(), make_invocation())

    assert result.operation == "knowledge.retrieve@v1"
    assert resolver.retrieval_calls == 1


def test_executor_rejects_scope_resolved_for_another_principal(clock) -> None:
    service, provider, _ = make_service()
    resolver = FixedScopeResolver(
        make_scope().model_copy(update={"principal_ref": "principal:other"})
    )

    with pytest.raises(RAGValidationError) as raised:
        KnowledgeToolExecutor(service, resolver).retrieve(make_request(), make_invocation())

    assert raised.value.failure.code is RAGFailureCode.AUTHORIZATION_DENIED
    assert provider.retrieval_calls == 0


def test_document_content_requires_a_new_exact_authorization(clock) -> None:
    authorizer = RecordingAuthorizer()
    service, provider, _ = make_service(authorizer=authorizer)
    executor = KnowledgeToolExecutor(service, FixedScopeResolver(make_scope()))

    retrieval = executor.retrieve(make_request(), make_invocation())
    citation = retrieval.evidence_set.items[0].citation
    document = executor.get_document_content(
        DocumentContentRequest(
            corpus_alias="policy",
            source_ref=citation.source_ref,
            citation_ref=citation.citation_ref,
            purpose="support",
            max_characters=2_000,
        ),
        make_invocation(),
    )

    assert [call.action.value for call in authorizer.calls] == [
        "knowledge.retrieve",
        "knowledge.get_document_content",
    ]
    assert provider.document_calls == 1
    assert document.policy_decision_ref == "decision-2"
    assert "seven years" in document.content.parts[0].text
    assert "seven years" not in str(document.model_dump())


def test_denied_document_read_never_reaches_provider(clock) -> None:
    authorizer = RecordingAuthorizer(allowed=False)
    service, provider, _ = make_service(authorizer=authorizer)
    executor = KnowledgeToolExecutor(service, FixedScopeResolver(make_scope()))

    with pytest.raises(RAGAuthorizationError):
        executor.get_document_content(
            DocumentContentRequest(
                corpus_alias="policy",
                source_ref="source:retention",
                citation_ref="citation:prior",
                purpose="support",
            ),
            make_invocation(),
        )

    assert provider.document_calls == 0
