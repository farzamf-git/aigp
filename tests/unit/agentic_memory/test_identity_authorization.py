from agentic_harness.execution.memory import (
    InMemoryMemoryStore,
    MemoryAccessContext,
    MemoryQuery,
    PolicyMemoryRetriever,
    RetrievalMode,
    RetrievalPolicy,
)


def test_memory_retrieval_authorizes_before_provider_access():
    calls = []
    context = MemoryAccessContext(
        tenant_ref="tenant-ref",
        authority_ref="authority-1",
        authority_version=2,
    )
    PolicyMemoryRetriever(
        InMemoryMemoryStore(),
        RetrievalPolicy(mode=RetrievalMode.ADVISORY),
        authorize=calls.append,
    ).retrieve(MemoryQuery(query="delivery", access_context=context))
    assert len(calls) == 1
    assert calls[0].operation == "retrieve"
    assert calls[0].context == context
