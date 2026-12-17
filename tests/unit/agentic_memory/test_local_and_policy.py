"""Offline providers and retrieval-mode behavior."""

from datetime import UTC, datetime, timedelta

from agentic_harness.execution.memory import (
    InMemoryMemoryStore,
    MemoryQuery,
    MemoryRecordDraft,
    MetadataFilter,
    MetadataOperator,
    PolicyMemoryRetriever,
    RetrievalMode,
    RetrievalPolicy,
)


def _store() -> InMemoryMemoryStore:
    store = InMemoryMemoryStore()
    store.create_records(
        (
            MemoryRecordDraft(
                request_identifier="approved",
                namespace="/shared/facts",
                content="Customer prefers paperless delivery",
                timestamp=datetime.now(UTC),
                metadata={"approval": "confirmed"},
            ),
            MemoryRecordDraft(
                request_identifier="stale",
                namespace="/shared/facts",
                content="Customer previously preferred postal delivery",
                timestamp=datetime.now(UTC) - timedelta(days=100),
                metadata={"approval": "confirmed"},
            ),
            MemoryRecordDraft(
                request_identifier="pending",
                namespace="/shared/facts",
                content="Customer prefers express delivery",
                timestamp=datetime.now(UTC),
                metadata={"approval": "pending"},
            ),
        )
    )
    return store


def test_in_memory_retrieval_filters_and_scores_records():
    page = _store().retrieve(
        MemoryQuery(
            query="customer delivery preference",
            namespace="/shared/facts",
            filters=(
                MetadataFilter(
                    key="approval",
                    operator=MetadataOperator.EQUALS,
                    value="confirmed",
                ),
            ),
        )
    )
    assert len(page.records) == 2
    assert all(record.score and record.score > 0 for record in page.records)
    assert all(record.metadata["approval"] == "confirmed" for record in page.records)


def test_off_mode_never_calls_provider():
    class BrokenStore:
        def retrieve(self, query):
            raise AssertionError("provider must not be called")

    outcome = PolicyMemoryRetriever(
        BrokenStore(),
        RetrievalPolicy(mode=RetrievalMode.OFF),
    ).retrieve(MemoryQuery(query="anything"))
    assert outcome.records == ()
    assert outcome.provider_result_count == 0


def test_shadow_observes_but_exposes_no_records():
    events = []
    outcome = PolicyMemoryRetriever(
        _store(),
        RetrievalPolicy(mode=RetrievalMode.SHADOW),
        on_event=lambda event, **fields: events.append((event, fields)),
    ).retrieve(MemoryQuery(query="customer delivery", namespace="/shared/facts"))
    assert outcome.provider_result_count == 3
    assert outcome.filtered_result_count == 3
    assert outcome.records == ()
    assert events[-1][1]["mode"] == "shadow"


def test_advisory_policy_applies_age_metadata_and_context_limits():
    outcome = PolicyMemoryRetriever(
        _store(),
        RetrievalPolicy(
            mode=RetrievalMode.ADVISORY,
            max_age_days=30,
            required_metadata={"approval": "confirmed"},
            max_total_characters=100,
        ),
    ).retrieve(MemoryQuery(query="customer delivery", namespace="/shared/facts"))
    assert len(outcome.records) == 1
    assert "paperless" in outcome.records[0].content
