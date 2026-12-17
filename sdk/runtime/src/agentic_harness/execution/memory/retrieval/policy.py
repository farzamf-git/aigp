"""Retrieval modes and bounded advisory-context selection."""

from __future__ import annotations

import contextlib
from datetime import timedelta
from enum import StrEnum

from pydantic import Field

from agentic_harness.execution.memory.contracts.models import (
    MemoryAuthorizationRequest,
    MemoryOperation,
    MemoryQuery,
    MemoryRecord,
    MemoryResourceType,
    utc_now,
)
from agentic_harness.execution.memory.contracts.ports import (
    LongTermMemoryStore,
    MemoryAuthorizer,
    SpanHook,
    evidence_fields,
    noop_event,
    noop_span,
)
from agentic_harness.shared.contracts import ImmutableSchema


class RetrievalMode(StrEnum):
    """How retrieved memory affects a caller."""

    OFF = "off"
    SHADOW = "shadow"
    ADVISORY = "advisory"


class RetrievalPolicy(ImmutableSchema):
    """Safety and context-budget constraints applied after provider retrieval."""

    mode: RetrievalMode = RetrievalMode.OFF
    max_results: int = Field(default=5, ge=1, le=100)
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)
    max_age_days: int | None = Field(default=None, ge=1)
    max_total_characters: int = Field(default=8000, ge=1)
    required_metadata: dict[str, str] = Field(default_factory=dict)


class RetrievalOutcome(ImmutableSchema):
    """Visible records plus non-sensitive shadow/advisory accounting."""

    mode: RetrievalMode
    records: tuple[MemoryRecord, ...] = ()
    provider_result_count: int = 0
    filtered_result_count: int = 0


class PolicyMemoryRetriever:
    """Apply retrieval mode and bounded policy around a long-term store."""

    def __init__(
        self,
        store: LongTermMemoryStore,
        policy: RetrievalPolicy,
        *,
        on_event=noop_event,
        span: SpanHook = noop_span,
        authorize: MemoryAuthorizer | None = None,
        memory_id: str | None = None,
    ) -> None:
        self._store = store
        self._policy = policy
        self._on_event = on_event
        self._span = span
        self._authorize = authorize
        self._memory_id = memory_id or getattr(store, "memory_id", None)

    def retrieve(self, query: MemoryQuery) -> RetrievalOutcome:
        """Retrieve without logging query text, content, or actor identifiers."""
        if self._policy.mode == RetrievalMode.OFF:
            self._emit("memory_retrieval", mode="off", provider_result_count=0)
            self._emit("memory.read", operation="retrieve", status="disabled", mode="off")
            return RetrievalOutcome(mode=RetrievalMode.OFF)
        if self._authorize is not None:
            self._authorize(
                MemoryAuthorizationRequest(
                    operation=MemoryOperation.RETRIEVE,
                    resource_type=MemoryResourceType.NAMESPACE,
                    memory_id=self._memory_id,
                    namespace=query.namespace,
                    namespace_path=query.namespace_path,
                    context=query.access_context,
                )
            )

        bounded_query = query.model_copy(
            update={"top_k": min(query.top_k, self._policy.max_results)}
        )
        with self._span("memory.retrieve", mode=self._policy.mode.value):
            page = self._store.retrieve(bounded_query)
        visible: list[MemoryRecord] = []
        character_count = 0
        cutoff = (
            utc_now() - timedelta(days=self._policy.max_age_days)
            if self._policy.max_age_days is not None
            else None
        )
        for record in page.records:
            if len(visible) >= self._policy.max_results:
                break
            if record.score is not None and record.score < self._policy.min_score:
                continue
            if cutoff is not None and record.created_at < cutoff:
                continue
            if any(
                str(record.metadata.get(key)) != value
                for key, value in self._policy.required_metadata.items()
            ):
                continue
            if character_count + len(record.content) > self._policy.max_total_characters:
                continue
            visible.append(record)
            character_count += len(record.content)

        legacy_fields = {
            "mode": self._policy.mode.value,
            "provider_result_count": len(page.records),
            "filtered_result_count": len(visible),
        }
        self._emit("memory_retrieval", **legacy_fields)
        self._emit(
            "memory.read",
            operation="retrieve",
            status="success",
            **legacy_fields,
            **evidence_fields(query.access_context),
        )
        return RetrievalOutcome(
            mode=self._policy.mode,
            records=tuple(visible) if self._policy.mode == RetrievalMode.ADVISORY else (),
            provider_result_count=len(page.records),
            filtered_result_count=len(visible),
        )

    def _emit(self, event: str, **fields) -> None:
        with contextlib.suppress(Exception):
            self._on_event(event, **fields)
