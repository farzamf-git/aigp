"""Authorization, tenancy, cache, provider, and abstention behavior."""

from __future__ import annotations

import pytest

from agentic_harness.execution.rag import (
    InMemoryRetrievalCache,
    ProviderRetrievalResult,
    ProviderRetrievedItem,
    RAGAuthorizationError,
    RAGFailureCode,
    RAGProviderError,
    RAGService,
    RAGUnsupportedError,
    RAGValidationError,
    RetrievalExecutionRequirements,
    RetrievalStrategy,
)

from .conftest import (
    RecordingAuthorizer,
    make_provider,
    make_request,
    make_scope,
    make_service,
    make_state,
)


def test_authorization_happens_before_cache_and_retrieval(clock) -> None:
    events: list[str] = []
    state = make_state(content_cache_allowed=True)
    provider = make_provider(state)
    original_retrieve = provider.retrieve

    def retrieve(*args, **kwargs):
        events.append("retrieve")
        return original_retrieve(*args, **kwargs)

    provider.retrieve = retrieve
    authorizer = RecordingAuthorizer(events=events)

    class Cache(InMemoryRetrievalCache):
        def get(self, key):
            events.append("cache")
            return super().get(key)

    service, _, _ = make_service(
        state=state,
        provider=provider,
        authorizer=authorizer,
        cache=Cache(),
    )
    service.retrieve(make_request(), make_scope())

    assert events == ["authorize", "cache", "retrieve"]


def test_denial_prevents_cache_lookup_and_provider_retrieval(clock) -> None:
    state = make_state(content_cache_allowed=True)
    provider = make_provider(state)
    cache = InMemoryRetrievalCache()
    service, _, _ = make_service(
        state=state,
        provider=provider,
        authorizer=RecordingAuthorizer(allowed=False),
        cache=cache,
    )

    with pytest.raises(RAGAuthorizationError) as raised:
        service.retrieve(make_request(), make_scope())

    assert raised.value.failure.code is RAGFailureCode.AUTHORIZATION_DENIED
    assert cache.get_calls == 0
    assert provider.describe_calls == 0
    assert provider.retrieval_calls == 0


def test_warmed_cache_is_reauthorized_and_revalidated(clock) -> None:
    state = make_state(content_cache_allowed=True)
    cache = InMemoryRetrievalCache()
    service, provider, authorizer = make_service(state=state, cache=cache)

    first = service.retrieve(make_request(), make_scope())
    second = service.retrieve(make_request(), make_scope())

    assert first.evidence_set.cache_hit is False
    assert second.evidence_set.cache_hit is True
    assert provider.retrieval_calls == 1
    assert len(authorizer.calls) == 2
    assert cache.get_calls == 2


def test_local_provider_applies_mandatory_tenant_filter(clock) -> None:
    service, _, _ = make_service()
    result = service.retrieve(make_request(), make_scope())

    assert [item.evidence.source_ref for item in result.evidence_set.items] == [
        "source:retention"
    ]
    assert result.evidence_set.items[0].citation.page == 2


def test_post_retrieval_tenant_mismatch_is_a_hard_failure(clock) -> None:
    state = make_state()
    provider = make_provider(state)

    class MaliciousProvider:
        def capabilities(self):
            return provider.capabilities()

        def describe(self, corpus):
            return provider.describe(corpus)

        def retrieve(self, request, scope):
            del scope
            return ProviderRetrievalResult(
                provider_target_ref=state.active_revision.provider_target_ref,
                corpus_alias=request.corpus_alias,
                revision_id=request.revision_id,
                items=(
                    ProviderRetrievedItem(
                        source_ref="source:wrong",
                        source_revision_ref="source-revision-1",
                        chunk_ref="chunk-wrong",
                        content_text="cross tenant content",
                        metadata={"tenant_id": "tenant-b"},
                        score=0.9,
                    ),
                ),
            )

    malicious = MaliciousProvider()
    service = RAGService(
        lifecycle=malicious,
        retrieval=malicious,
        capabilities=malicious,
        authorizer=RecordingAuthorizer(),
    )

    with pytest.raises(RAGValidationError) as raised:
        service.retrieve(make_request(), make_scope())
    assert raised.value.failure.code is RAGFailureCode.TENANCY_VIOLATION


def test_invalid_provider_response_is_never_cached(clock) -> None:
    state = make_state(content_cache_allowed=True)
    provider = make_provider(state)
    cache = InMemoryRetrievalCache()
    original_retrieve = provider.retrieve

    def retrieve(request, scope):
        result = original_retrieve(request, scope)
        return result.model_copy(
            update={
                "items": (
                    result.items[0].model_copy(
                        update={"metadata": {"tenant_id": "tenant-b"}}
                    ),
                )
            }
        )

    provider.retrieve = retrieve
    service, _, _ = make_service(state=state, provider=provider, cache=cache)

    with pytest.raises(RAGValidationError):
        service.retrieve(make_request(), make_scope())
    assert cache.put_calls == 0


def test_no_results_and_low_scores_produce_explicit_abstention(clock) -> None:
    service, _, _ = make_service()
    no_results = service.retrieve(make_request(query="unrelated terminology"), make_scope())
    assert no_results.evidence_set.abstention.code.value == "insufficient_relevance"
    assert no_results.evidence_set.items == ()

    empty_provider = make_provider()
    empty_provider._documents = ()
    empty_service, _, _ = make_service(provider=empty_provider)
    empty = empty_service.retrieve(make_request(), make_scope())
    assert empty.evidence_set.abstention.code.value == "no_results"


@pytest.mark.parametrize(
    ("request_strategy", "scope_strategy"),
    [
        (RetrievalStrategy.AGENTIC, RetrievalStrategy.RETRIEVE),
        (RetrievalStrategy.RETRIEVE, RetrievalStrategy.AGENTIC),
    ],
)
def test_release_one_rejects_agentic_without_downgrade(
    clock,
    request_strategy,
    scope_strategy,
) -> None:
    service, provider, _ = make_service()
    with pytest.raises(RAGUnsupportedError):
        service.retrieve(
            make_request(strategy=request_strategy),
            make_scope(strategy=scope_strategy),
        )
    assert provider.retrieval_calls == 0


def test_effective_strategy_cannot_silently_change_caller_intent(clock) -> None:
    service, provider, _ = make_service()
    with pytest.raises(RAGValidationError):
        service.retrieve(
            make_request(strategy=RetrievalStrategy.RETRIEVE_RERANK),
            make_scope(strategy=RetrievalStrategy.RETRIEVE),
        )
    assert provider.retrieval_calls == 0


def test_release_one_rejects_streaming_or_provider_generation(clock) -> None:
    state = make_state()
    state = state.model_copy(
        update={
            "definition": state.definition.model_copy(
                update={
                    "execution": RetrievalExecutionRequirements(streaming=True)
                }
            )
        }
    )
    service, provider, _ = make_service(state=state)
    with pytest.raises(RAGUnsupportedError):
        service.retrieve(make_request(), make_scope())
    assert provider.retrieval_calls == 0


def test_provider_failure_is_normalized_without_message_leak(clock) -> None:
    provider = make_provider()
    provider._fail_retrieval = True
    service, _, _ = make_service(provider=provider)

    with pytest.raises(RAGProviderError) as raised:
        service.retrieve(make_request(), make_scope())

    assert raised.value.failure.code is RAGFailureCode.PROVIDER_UNAVAILABLE
    assert raised.value.failure.provider_error_type == "TimeoutError"
    assert "injected local provider failure" not in str(raised.value)
