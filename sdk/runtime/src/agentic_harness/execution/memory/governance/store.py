"""Authorization-first wrapper with privacy-safe memory evidence hooks."""

from __future__ import annotations

import contextlib
from collections.abc import Iterable
from typing import Any

from agentic_harness.execution.memory.contracts.models import (
    BatchWriteResult,
    EventPage,
    MemoryAuthorizationRequest,
    MemoryEvent,
    MemoryOperation,
    MemoryPage,
    MemoryQuery,
    MemoryRecord,
    MemoryRecordDraft,
    MemoryResourceType,
)
from agentic_harness.execution.memory.contracts.ports import (
    EventHook,
    MemoryAuthorizer,
    MemoryEvidenceProvider,
    evidence_fields,
    no_evidence,
    noop_event,
)


class GovernedMemoryStore:
    """Wrap any memory provider with authorization-before-effect semantics.

    The wrapper is provider-neutral and optional. It emits only operation names,
    bounded counts/statuses, and opaque evidence references; request payloads,
    memory content, actor IDs, session IDs, and credentials never enter events.
    """

    def __init__(
        self,
        store: Any,
        *,
        memory_id: str | None = None,
        authorize: MemoryAuthorizer | None = None,
        evidence_provider: MemoryEvidenceProvider = no_evidence,
        on_event: EventHook = noop_event,
    ) -> None:
        self._store = store
        self._memory_id = memory_id or getattr(store, "memory_id", None)
        self._authorize = authorize
        self._evidence_provider = evidence_provider
        self._on_event = on_event

    def create_event(self, event: MemoryEvent) -> MemoryEvent:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.CREATE_EVENT,
                resource_type=MemoryResourceType.SESSION,
                memory_id=self._memory_id,
                actor_id=event.actor_id,
                session_id=event.session_id,
                context=self._evidence(),
            ),
            lambda: self._store.create_event(event),
        )

    def get_event(self, actor_id: str, session_id: str, event_id: str) -> MemoryEvent | None:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.GET_EVENT,
                resource_type=MemoryResourceType.SESSION,
                memory_id=self._memory_id,
                actor_id=actor_id,
                session_id=session_id,
                record_id=event_id,
                context=self._evidence(),
            ),
            lambda: self._store.get_event(actor_id, session_id, event_id),
        )

    def list_events(
        self,
        actor_id: str,
        session_id: str,
        *,
        max_results: int = 100,
        next_token: str | None = None,
        include_payloads: bool = True,
    ) -> EventPage:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.LIST_EVENTS,
                resource_type=MemoryResourceType.SESSION,
                memory_id=self._memory_id,
                actor_id=actor_id,
                session_id=session_id,
                context=self._evidence(),
            ),
            lambda: self._store.list_events(
                actor_id,
                session_id,
                max_results=max_results,
                next_token=next_token,
                include_payloads=include_payloads,
            ),
        )

    def delete_event(self, actor_id: str, session_id: str, event_id: str) -> bool:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.DELETE_EVENT,
                resource_type=MemoryResourceType.SESSION,
                memory_id=self._memory_id,
                actor_id=actor_id,
                session_id=session_id,
                record_id=event_id,
                context=self._evidence(),
            ),
            lambda: self._store.delete_event(actor_id, session_id, event_id),
        )

    def create_records(
        self,
        records: Iterable[MemoryRecordDraft],
        *,
        client_token: str | None = None,
    ) -> BatchWriteResult:
        materialized = tuple(records)
        namespaces = {record.namespace for record in materialized}
        if len(namespaces) > 1:
            raise ValueError("one governed batch cannot span memory namespaces")
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.CREATE_RECORDS,
                resource_type=MemoryResourceType.NAMESPACE,
                memory_id=self._memory_id,
                namespace=next(iter(namespaces), None),
                context=self._evidence(),
            ),
            lambda: self._store.create_records(materialized, client_token=client_token),
        )

    def get_record(
        self,
        record_id: str,
        *,
        namespace: str | None = None,
    ) -> MemoryRecord | None:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.GET_RECORD,
                resource_type=MemoryResourceType.RECORD,
                memory_id=self._memory_id,
                namespace=namespace,
                record_id=record_id,
                context=self._evidence(),
            ),
            lambda: self._store.get_record(record_id, namespace=namespace),
        )

    def list_records(self, **kwargs: Any) -> MemoryPage:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.LIST_RECORDS,
                resource_type=MemoryResourceType.NAMESPACE,
                memory_id=self._memory_id,
                namespace=kwargs.get("namespace"),
                namespace_path=kwargs.get("namespace_path"),
                context=self._evidence(),
            ),
            lambda: self._store.list_records(**kwargs),
        )

    def retrieve(self, query: MemoryQuery) -> MemoryPage:
        context = query.access_context or self._evidence()
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.RETRIEVE,
                resource_type=MemoryResourceType.NAMESPACE,
                memory_id=self._memory_id,
                namespace=query.namespace,
                namespace_path=query.namespace_path,
                context=context,
            ),
            lambda: self._store.retrieve(query),
        )

    def update_record(self, record_id: str, **kwargs: Any) -> BatchWriteResult:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.UPDATE_RECORD,
                resource_type=MemoryResourceType.RECORD,
                memory_id=self._memory_id,
                namespace=kwargs.get("namespace") or kwargs.get("source_namespace"),
                record_id=record_id,
                context=self._evidence(),
            ),
            lambda: self._store.update_record(record_id, **kwargs),
        )

    def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.DELETE_RECORD,
                resource_type=MemoryResourceType.RECORD,
                memory_id=self._memory_id,
                namespace=namespace,
                record_id=record_id,
                context=self._evidence(),
            ),
            lambda: self._store.delete_record(record_id, namespace=namespace),
        )

    def delete_records(
        self,
        records: Iterable[tuple[str, str | None]],
    ) -> BatchWriteResult:
        materialized = tuple(records)
        namespaces = {namespace for _, namespace in materialized}
        if len(namespaces) > 1:
            raise ValueError("one governed batch cannot span memory namespaces")
        return self._effect(
            MemoryAuthorizationRequest(
                operation=MemoryOperation.DELETE_RECORDS,
                resource_type=MemoryResourceType.NAMESPACE,
                memory_id=self._memory_id,
                namespace=next(iter(namespaces), None),
                context=self._evidence(),
            ),
            lambda: self._store.delete_records(materialized),
        )

    def _effect(
        self,
        request: MemoryAuthorizationRequest,
        invoke,
    ):
        if self._authorize is not None:
            self._authorize(request)
        evidence = request.context
        event = (
            "memory.read"
            if request.operation
            in {
                MemoryOperation.GET_EVENT,
                MemoryOperation.LIST_EVENTS,
                MemoryOperation.GET_RECORD,
                MemoryOperation.LIST_RECORDS,
                MemoryOperation.RETRIEVE,
            }
            else "memory.write"
        )
        try:
            result = invoke()
        except Exception as error:
            self._emit(
                event,
                operation=request.operation.value,
                status="failure",
                error_type=type(error).__name__,
                **evidence_fields(evidence),
            )
            raise
        self._emit(
            event,
            operation=request.operation.value,
            status="success",
            **evidence_fields(evidence),
        )
        return result

    def _evidence(self):
        try:
            return self._evidence_provider()
        except Exception:
            return None

    def _emit(self, name: str, **fields: Any) -> None:
        with contextlib.suppress(Exception):
            self._on_event(name, **fields)
