"""Conditional ledger transitions and idempotent publication."""

from datetime import UTC, datetime

import pytest

from agentic_harness.execution.memory import (
    BatchWriteResult,
    InMemoryMemoryStore,
    InMemoryRevisionLedger,
    MemoryPublisher,
    MemoryRecordDraft,
    MemoryRevision,
    MemoryValidationError,
    PublicationError,
    PublicationStatus,
    RecordWriteResult,
    RecordWriteStatus,
    RevisionConflictError,
)


def _draft(content="verified fact") -> MemoryRecordDraft:
    return MemoryRecordDraft(
        request_identifier="caller-value-is-replaced",
        namespace="/shared/facts",
        content=content,
        timestamp=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_in_memory_ledger_enforces_unique_revision_and_expected_status():
    ledger = InMemoryRevisionLedger()
    revision = MemoryRevision(logical_id="fact-1", version=1, draft=_draft())
    ledger.put(revision)
    with pytest.raises(RevisionConflictError, match="already exists"):
        ledger.put(revision)
    with pytest.raises(RevisionConflictError, match="cannot transition"):
        ledger.transition(
            "fact-1",
            1,
            expected=frozenset({PublicationStatus.CONFIRMED}),
            status=PublicationStatus.SUPERSEDED,
        )


def test_publisher_is_idempotent_and_returns_confirmed_revision():
    class CountingStore(InMemoryMemoryStore):
        calls = 0

        def create_records(self, records, *, client_token=None):
            self.calls += 1
            return super().create_records(records, client_token=client_token)

    store = CountingStore()
    ledger = InMemoryRevisionLedger()
    publisher = MemoryPublisher(store, ledger)

    first = publisher.publish("fact-1", 1, _draft())
    second = publisher.publish("fact-1", 1, _draft())

    assert first.status == PublicationStatus.CONFIRMED
    assert second == first
    assert first.provider_record_id
    assert store.calls == 1
    assert first.draft.request_identifier.startswith("publication_1_")


def test_publisher_rejects_same_revision_with_different_content():
    publisher = MemoryPublisher(InMemoryMemoryStore(), InMemoryRevisionLedger())
    publisher.publish("fact-1", 1, _draft("first"))
    with pytest.raises(RevisionConflictError, match="different content"):
        publisher.publish("fact-1", 1, _draft("changed"))


def test_failed_publication_is_recorded_and_can_be_retried():
    class FlakyStore:
        calls = 0

        def create_records(self, records, *, client_token=None):
            self.calls += 1
            records = tuple(records)
            if self.calls == 1:
                return BatchWriteResult(
                    failed=(
                        RecordWriteResult(
                            request_identifier=records[0].request_identifier,
                            status=RecordWriteStatus.FAILED,
                            error_message="provider rejected record",
                        ),
                    )
                )
            return BatchWriteResult(
                successful=(
                    RecordWriteResult(
                        record_id="mem-" + "a" * 36,
                        request_identifier=records[0].request_identifier,
                        status=RecordWriteStatus.SUCCEEDED,
                    ),
                )
            )

    ledger = InMemoryRevisionLedger()
    publisher = MemoryPublisher(FlakyStore(), ledger)
    with pytest.raises(PublicationError, match="provider rejected"):
        publisher.publish("fact-1", 1, _draft())
    assert ledger.get("fact-1", 1).status == PublicationStatus.FAILED

    confirmed = publisher.publish("fact-1", 1, _draft())
    assert confirmed.status == PublicationStatus.CONFIRMED


def test_supersede_and_invalidate_are_explicit_transitions():
    store = InMemoryMemoryStore()
    publisher = MemoryPublisher(store, InMemoryRevisionLedger())
    publisher.publish("fact-1", 1, _draft())
    superseded = publisher.supersede("fact-1", 1)
    assert superseded.status == PublicationStatus.SUPERSEDED
    assert store.get_record(superseded.provider_record_id or "") is None

    publisher.publish("fact-2", 1, _draft())
    invalidated = publisher.invalidate("fact-2", 1)
    assert invalidated.status == PublicationStatus.INVALIDATED
    assert store.get_record(invalidated.provider_record_id or "") is None


def test_lifecycle_deletes_by_record_id_and_exact_revision_namespace():
    class RecordingStore(InMemoryMemoryStore):
        def __init__(self):
            super().__init__()
            self.deletions = []

        def delete_record(self, record_id, *, namespace=None):
            self.deletions.append((record_id, namespace))
            return super().delete_record(record_id, namespace=namespace)

    store = RecordingStore()
    publisher = MemoryPublisher(store, InMemoryRevisionLedger())
    published = publisher.publish("fact-1", 1, _draft())

    publisher.invalidate("fact-1", 1)

    assert store.deletions == [(published.provider_record_id, _draft().namespace)]


def test_lifecycle_transition_does_not_hide_provider_delete_failure():
    class DeleteFailureStore(InMemoryMemoryStore):
        def delete_record(self, record_id, *, namespace=None):
            del record_id, namespace
            raise RuntimeError("delete failed")

    store = DeleteFailureStore()
    ledger = InMemoryRevisionLedger()
    publisher = MemoryPublisher(store, ledger)
    publisher.publish("fact-1", 1, _draft())

    with pytest.raises(RuntimeError, match="delete failed"):
        publisher.invalidate("fact-1", 1)
    assert ledger.get("fact-1", 1).status == PublicationStatus.CONFIRMED


def test_lifecycle_retries_transient_agentcore_delete_consistency():
    class EventuallyDeleteableStore(InMemoryMemoryStore):
        def __init__(self):
            super().__init__()
            self.delete_calls = 0

        def delete_record(self, record_id, *, namespace=None):
            self.delete_calls += 1
            if self.delete_calls < 3:
                raise MemoryValidationError(
                    "provider detail must not escape",
                    operation="delete_memory_record",
                    code="ValidationException",
                )
            return super().delete_record(record_id, namespace=namespace)

    store = EventuallyDeleteableStore()
    ledger = InMemoryRevisionLedger()
    sleeps = []
    publisher = MemoryPublisher(
        store,
        ledger,
        delete_retry_attempts=3,
        delete_retry_delay_seconds=0.25,
        sleep=sleeps.append,
    )
    publisher.publish("fact-1", 1, _draft())

    invalidated = publisher.invalidate("fact-1", 1)

    assert invalidated.status is PublicationStatus.INVALIDATED
    assert store.delete_calls == 3
    assert sleeps == [0.25, 0.25]


def test_lifecycle_exhausts_transient_delete_retries_before_transition():
    class NeverDeleteableStore(InMemoryMemoryStore):
        def __init__(self):
            super().__init__()
            self.delete_calls = 0

        def delete_record(self, record_id, *, namespace=None):
            del record_id, namespace
            self.delete_calls += 1
            raise MemoryValidationError(
                "provider detail must not escape",
                operation="delete_memory_record",
                code="ValidationException",
            )

    store = NeverDeleteableStore()
    ledger = InMemoryRevisionLedger()
    publisher = MemoryPublisher(
        store,
        ledger,
        delete_retry_attempts=2,
        delete_retry_delay_seconds=0,
        sleep=lambda _seconds: None,
    )
    publisher.publish("fact-1", 1, _draft())

    with pytest.raises(MemoryValidationError):
        publisher.supersede("fact-1", 1)

    assert store.delete_calls == 2
    assert ledger.get("fact-1", 1).status is PublicationStatus.CONFIRMED
