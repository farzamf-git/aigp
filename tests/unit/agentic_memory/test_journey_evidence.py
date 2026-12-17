"""Authorization-first memory operations and revision evidence."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agentic_harness.execution.memory import (
    GovernedMemoryStore,
    InMemoryMemoryStore,
    InMemoryRevisionLedger,
    MemoryAccessContext,
    MemoryPublisher,
    MemoryQuery,
    MemoryRecordDraft,
    PublicationStatus,
)


def _context() -> MemoryAccessContext:
    return MemoryAccessContext(
        journey_id="jrn_opaque",
        principal_ref="ref_principal",
        authority_ref="ref_authority",
        authority_version=2,
        decision_ref="ref_decision",
    )


def _draft() -> MemoryRecordDraft:
    return MemoryRecordDraft(
        request_identifier="safe_request",
        namespace="/shared/facts",
        content="sensitive memory content",
        timestamp=datetime(2026, 9, 21, tzinfo=UTC),
    )


def test_governed_store_authorizes_before_read_and_emits_no_query_or_content() -> None:
    order: list[str] = []
    events = []

    class Store(InMemoryMemoryStore):
        def retrieve(self, query):
            order.append("provider")
            return super().retrieve(query)

    store = GovernedMemoryStore(
        Store(),
        authorize=lambda request: order.append(request.operation.value),
        evidence_provider=_context,
        on_event=lambda event, **fields: events.append((event, fields)),
    )
    store.retrieve(MemoryQuery(query="private customer query", access_context=_context()))

    assert order == ["retrieve", "provider"]
    assert events[-1][0] == "memory.read"
    assert events[-1][1]["journey_id"] == "jrn_opaque"
    rendered = repr(events)
    assert "private customer query" not in rendered
    assert "sensitive memory content" not in rendered


def test_denied_memory_write_never_reaches_provider() -> None:
    provider_called = False

    class Store(InMemoryMemoryStore):
        def create_records(self, records, *, client_token=None):
            nonlocal provider_called
            provider_called = True
            return super().create_records(records, client_token=client_token)

    store = GovernedMemoryStore(
        Store(),
        authorize=lambda *_args: (_ for _ in ()).throw(PermissionError("denied")),
        evidence_provider=_context,
    )
    with pytest.raises(PermissionError):
        store.create_records((_draft(),))
    assert provider_called is False


def test_publication_authorizes_before_ledger_and_emits_write_and_revision() -> None:
    order: list[str] = []
    events = []

    class Ledger(InMemoryRevisionLedger):
        def get(self, logical_id, version):
            order.append("ledger")
            return super().get(logical_id, version)

    publisher = MemoryPublisher(
        InMemoryMemoryStore(),
        Ledger(),
        authorize=lambda request: order.append(request.operation.value),
        evidence_provider=_context,
        on_event=lambda event, **fields: events.append((event, fields)),
    )
    revision = publisher.publish("fact-1", 1, _draft())

    assert revision.status is PublicationStatus.CONFIRMED
    assert order[:2] == ["publish", "ledger"]
    assert [event for event, _ in events[-2:]] == ["memory.write", "memory.revision"]
    assert all(fields["journey_id"] == "jrn_opaque" for _, fields in events[-2:])
    assert "sensitive memory content" not in repr(events)
