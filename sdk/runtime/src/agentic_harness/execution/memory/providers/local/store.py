"""No-op and deterministic in-memory memory providers."""

from __future__ import annotations

import math
import re
import threading
import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from agentic_harness.execution.memory.contracts.models import (
    BatchWriteResult,
    EventPage,
    MemoryEvent,
    MemoryPage,
    MemoryQuery,
    MemoryRecord,
    MemoryRecordDraft,
    MetadataFilter,
    MetadataOperator,
    RecordWriteResult,
    RecordWriteStatus,
)


class NoOpMemoryStore:
    """Disabled backend implementing both short- and long-term protocols."""

    def create_event(self, event: MemoryEvent) -> MemoryEvent:
        return event

    def get_event(self, actor_id: str, session_id: str, event_id: str) -> MemoryEvent | None:
        return None

    def list_events(
        self,
        actor_id: str,
        session_id: str,
        *,
        max_results: int = 100,
        next_token: str | None = None,
        include_payloads: bool = True,
    ) -> EventPage:
        return EventPage()

    def delete_event(self, actor_id: str, session_id: str, event_id: str) -> bool:
        return False

    def create_records(
        self,
        records: Iterable[MemoryRecordDraft],
        *,
        client_token: str | None = None,
    ) -> BatchWriteResult:
        return BatchWriteResult()

    def get_record(self, record_id: str, *, namespace: str | None = None) -> MemoryRecord | None:
        return None

    def list_records(
        self,
        *,
        namespace: str | None = None,
        namespace_path: str | None = None,
        strategy_id: str | None = None,
        max_results: int = 100,
        next_token: str | None = None,
    ) -> MemoryPage:
        return MemoryPage()

    def retrieve(self, query: MemoryQuery) -> MemoryPage:
        return MemoryPage()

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
    ) -> BatchWriteResult:
        return BatchWriteResult()

    def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
        return False

    def delete_records(
        self,
        records: Iterable[tuple[str, str | None]],
    ) -> BatchWriteResult:
        del records
        return BatchWriteResult()


def _page_slice[T](
    items: list[T], max_results: int, token: str | None
) -> tuple[list[T], str | None]:
    start = int(token or "0")
    end = min(start + max_results, len(items))
    return items[start:end], str(end) if end < len(items) else None


def _metadata_matches(metadata: dict[str, Any], predicate: MetadataFilter) -> bool:
    present = predicate.key in metadata
    if predicate.operator == MetadataOperator.EXISTS:
        return present
    if predicate.operator == MetadataOperator.NOT_EXISTS:
        return not present
    if not present:
        return False
    left = metadata[predicate.key]
    right = predicate.value
    if predicate.operator == MetadataOperator.EQUALS:
        return left == right
    if predicate.operator == MetadataOperator.CONTAINS:
        return right in left if isinstance(left, (str, tuple, list)) else False
    if predicate.operator == MetadataOperator.BEFORE:
        return left < right
    if predicate.operator == MetadataOperator.AFTER:
        return left > right
    if predicate.operator == MetadataOperator.GREATER_THAN:
        return left > right
    if predicate.operator == MetadataOperator.GREATER_THAN_OR_EQUALS:
        return left >= right
    if predicate.operator == MetadataOperator.LESS_THAN:
        return left < right
    if predicate.operator == MetadataOperator.LESS_THAN_OR_EQUALS:
        return left <= right
    return False


class InMemoryMemoryStore:
    """Thread-safe local provider with deterministic pagination and retrieval."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._events: dict[tuple[str, str, str], MemoryEvent] = {}
        self._records: dict[str, MemoryRecord] = {}
        self._requests: dict[str, str] = {}

    def create_event(self, event: MemoryEvent) -> MemoryEvent:
        event_id = event.event_id or f"1#{uuid.uuid4().hex}"
        stored = event.model_copy(update={"event_id": event_id}, deep=True)
        with self._lock:
            self._events[(event.actor_id, event.session_id, event_id)] = stored
        return stored

    def get_event(self, actor_id: str, session_id: str, event_id: str) -> MemoryEvent | None:
        with self._lock:
            return self._events.get((actor_id, session_id, event_id))

    def list_events(
        self,
        actor_id: str,
        session_id: str,
        *,
        max_results: int = 100,
        next_token: str | None = None,
        include_payloads: bool = True,
    ) -> EventPage:
        del include_payloads
        with self._lock:
            events = sorted(
                (
                    event
                    for (actor, session, _), event in self._events.items()
                    if actor == actor_id and session == session_id
                ),
                key=lambda event: (event.timestamp, event.event_id or ""),
            )
        page, token = _page_slice(events, max_results, next_token)
        return EventPage(events=tuple(page), next_token=token)

    def delete_event(self, actor_id: str, session_id: str, event_id: str) -> bool:
        with self._lock:
            return self._events.pop((actor_id, session_id, event_id), None) is not None

    def create_records(
        self,
        records: Iterable[MemoryRecordDraft],
        *,
        client_token: str | None = None,
    ) -> BatchWriteResult:
        del client_token
        results: list[RecordWriteResult] = []
        with self._lock:
            for draft in records:
                existing = self._requests.get(draft.request_identifier)
                record_id = existing or f"mem-{uuid.uuid4().hex}{uuid.uuid4().hex[:4]}"
                if existing is None:
                    self._requests[draft.request_identifier] = record_id
                    self._records[record_id] = MemoryRecord(
                        record_id=record_id,
                        content=draft.content,
                        strategy_id=draft.strategy_id or "direct",
                        namespaces=(draft.namespace,),
                        created_at=draft.timestamp,
                        metadata=dict(draft.metadata),
                    )
                results.append(
                    RecordWriteResult(
                        record_id=record_id,
                        request_identifier=draft.request_identifier,
                        status=RecordWriteStatus.SUCCEEDED,
                    )
                )
        return BatchWriteResult(successful=tuple(results))

    def get_record(self, record_id: str, *, namespace: str | None = None) -> MemoryRecord | None:
        with self._lock:
            record = self._records.get(record_id)
        if record is not None and namespace and namespace not in record.namespaces:
            return None
        return record

    def list_records(
        self,
        *,
        namespace: str | None = None,
        namespace_path: str | None = None,
        strategy_id: str | None = None,
        max_results: int = 100,
        next_token: str | None = None,
    ) -> MemoryPage:
        with self._lock:
            records = list(self._records.values())
        if namespace:
            records = [record for record in records if namespace in record.namespaces]
        if namespace_path:
            prefix = namespace_path.rstrip("*")
            records = [
                record
                for record in records
                if any(value.startswith(prefix) for value in record.namespaces)
            ]
        if strategy_id:
            records = [record for record in records if record.strategy_id == strategy_id]
        records.sort(key=lambda record: (record.created_at, record.record_id))
        page, token = _page_slice(records, max_results, next_token)
        return MemoryPage(records=tuple(page), next_token=token)

    def retrieve(self, query: MemoryQuery) -> MemoryPage:
        records = list(
            self.list_records(
                namespace=query.namespace,
                namespace_path=query.namespace_path,
                strategy_id=query.strategy_id,
                max_results=100,
            ).records
        )
        records = [
            record
            for record in records
            if all(_metadata_matches(record.metadata, predicate) for predicate in query.filters)
        ]
        terms = set(re.findall(r"[a-z0-9]+", query.query.lower()))
        scored: list[MemoryRecord] = []
        for record in records:
            content_terms = set(re.findall(r"[a-z0-9]+", record.content.lower()))
            score = len(terms & content_terms) / math.sqrt(max(len(terms) * len(content_terms), 1))
            if score > 0:
                scored.append(record.model_copy(update={"score": score}))
        scored.sort(key=lambda record: (-(record.score or 0), record.record_id))
        limit = min(query.top_k, query.max_results or query.top_k)
        page, token = _page_slice(scored, limit, query.next_token)
        return MemoryPage(records=tuple(page), next_token=token)

    def update_record(
        self,
        record_id: str,
        *,
        timestamp: datetime,
        content: str | None = None,
        namespace: str | None = None,
        source_namespace: str | None = None,
        strategy_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> BatchWriteResult:
        del timestamp, source_namespace
        with self._lock:
            current = self._records.get(record_id)
            if current is None:
                return BatchWriteResult(
                    failed=(
                        RecordWriteResult(
                            record_id=record_id,
                            status=RecordWriteStatus.FAILED,
                            error_message="record not found",
                        ),
                    )
                )
            self._records[record_id] = current.model_copy(
                update={
                    "content": content if content is not None else current.content,
                    "namespaces": (namespace,) if namespace else current.namespaces,
                    "strategy_id": strategy_id or current.strategy_id,
                    "metadata": metadata if metadata is not None else current.metadata,
                },
                deep=True,
            )
        return BatchWriteResult(
            successful=(RecordWriteResult(record_id=record_id, status=RecordWriteStatus.SUCCEEDED),)
        )

    def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
        with self._lock:
            record = self._records.get(record_id)
            if record is None or (namespace and namespace not in record.namespaces):
                return False
            del self._records[record_id]
        return True

    def delete_records(
        self,
        records: Iterable[tuple[str, str | None]],
    ) -> BatchWriteResult:
        successful: list[RecordWriteResult] = []
        failed: list[RecordWriteResult] = []
        with self._lock:
            for record_id, namespace in records:
                record = self._records.get(record_id)
                if record is None or (namespace is not None and namespace not in record.namespaces):
                    failed.append(
                        RecordWriteResult(
                            record_id=record_id,
                            status=RecordWriteStatus.FAILED,
                            error_message="record not found",
                        )
                    )
                    continue
                del self._records[record_id]
                successful.append(
                    RecordWriteResult(
                        record_id=record_id,
                        status=RecordWriteStatus.SUCCEEDED,
                    )
                )
        return BatchWriteResult(
            successful=tuple(successful),
            failed=tuple(failed),
        )
