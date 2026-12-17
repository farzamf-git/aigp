"""Dependency-inversion boundaries for memory providers and host observability."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable
from typing import Any, Protocol, runtime_checkable

from agentic_harness.execution.memory.contracts.models import (
    BatchWriteResult,
    EventPage,
    MemoryAccessContext,
    MemoryAuthorizationRequest,
    MemoryEvent,
    MemoryPage,
    MemoryQuery,
    MemoryRecord,
    MemoryRecordDraft,
    MemoryRevision,
    PublicationStatus,
)

EventHook = Callable[..., None]
SpanHook = Callable[..., "contextlib.AbstractContextManager[Any]"]
MemoryAuthorizer = Callable[[MemoryAuthorizationRequest], None]
MemoryEvidenceProvider = Callable[[], MemoryAccessContext | None]


def noop_event(*_args: Any, **_kwargs: Any) -> None:
    """Default host event hook."""


def noop_span(*_args: Any, **_kwargs: Any) -> contextlib.AbstractContextManager[Any]:
    """Default host span hook."""
    return contextlib.nullcontext()


def no_evidence() -> MemoryAccessContext | None:
    """Default evidence provider for standalone memory adoption."""

    return None


def evidence_fields(context: MemoryAccessContext | None) -> dict[str, str | int]:
    """Project only the package's allow-listed opaque evidence fields."""

    return context.as_event_attributes() if context is not None else {}


@runtime_checkable
class ShortTermMemoryStore(Protocol):
    """Stores and retrieves actor/session-scoped events."""

    def create_event(self, event: MemoryEvent) -> MemoryEvent: ...

    def get_event(self, actor_id: str, session_id: str, event_id: str) -> MemoryEvent | None: ...

    def list_events(
        self,
        actor_id: str,
        session_id: str,
        *,
        max_results: int = 100,
        next_token: str | None = None,
        include_payloads: bool = True,
    ) -> EventPage: ...

    def delete_event(self, actor_id: str, session_id: str, event_id: str) -> bool: ...


@runtime_checkable
class LongTermMemoryStore(Protocol):
    """Stores, retrieves, updates, and deletes curated long-term records."""

    def create_records(
        self,
        records: Iterable[MemoryRecordDraft],
        *,
        client_token: str | None = None,
    ) -> BatchWriteResult: ...

    def get_record(
        self, record_id: str, *, namespace: str | None = None
    ) -> MemoryRecord | None: ...

    def list_records(
        self,
        *,
        namespace: str | None = None,
        namespace_path: str | None = None,
        strategy_id: str | None = None,
        max_results: int = 100,
        next_token: str | None = None,
    ) -> MemoryPage: ...

    def retrieve(self, query: MemoryQuery) -> MemoryPage: ...

    def update_record(
        self,
        record_id: str,
        *,
        timestamp: Any,
        content: str | None = None,
        namespace: str | None = None,
        source_namespace: str | None = None,
        strategy_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> BatchWriteResult: ...

    def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool: ...

    def delete_records(
        self,
        records: Iterable[tuple[str, str | None]],
    ) -> BatchWriteResult: ...


@runtime_checkable
class MemoryConsistencyResultPort(Protocol):
    """Minimal result shape returned by a provider consistency barrier."""

    confirmed: bool
    attempts: int


@runtime_checkable
class MemoryConsistencyBarrier(Protocol):
    """Optional provider-specific acknowledged-before-visible barrier."""

    def wait_visible(
        self,
        record_id: str,
        *,
        namespace: str,
    ) -> MemoryConsistencyResultPort: ...

    def delete_and_confirm_absent(
        self,
        record_id: str,
        *,
        namespace: str,
    ) -> MemoryConsistencyResultPort: ...


@runtime_checkable
class RevisionLedger(Protocol):
    """Persists versioned publication state with conditional transitions."""

    def get(self, logical_id: str, version: int) -> MemoryRevision | None: ...

    def put(self, revision: MemoryRevision) -> None: ...

    def transition(
        self,
        logical_id: str,
        version: int,
        *,
        expected: frozenset[PublicationStatus],
        status: PublicationStatus,
        provider_record_id: str | None = None,
        failure_reason: str | None = None,
    ) -> MemoryRevision: ...
