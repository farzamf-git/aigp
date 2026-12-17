"""Immutable, provider-neutral memory value objects."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class ConversationRole(StrEnum):
    """AgentCore-compatible conversational event roles."""

    ASSISTANT = "ASSISTANT"
    USER = "USER"
    TOOL = "TOOL"
    OTHER = "OTHER"


DocumentValue = str | int | bool | float | list[Any] | dict[str, Any]


class EventPayload(ImmutableSchema):
    """One event payload entry.

    Exactly one of conversational text, JSON content, or bytes is present.
    """

    text: str | None = Field(default=None, min_length=1, max_length=100_000)
    role: ConversationRole | None = None
    json_content: dict[str, Any] | None = None
    blob: DocumentValue | None = None

    @model_validator(mode="after")
    def _exactly_one_payload(self) -> EventPayload:
        populated = sum(value is not None for value in (self.text, self.json_content, self.blob))
        if populated != 1:
            raise ValueError("exactly one event payload content type is required")
        if (self.text is None) != (self.role is None):
            raise ValueError("conversational text and role must be supplied together")
        return self


class MemoryEvent(ImmutableSchema):
    """A short-term event scoped to one actor and session."""

    actor_id: str = Field(min_length=1, max_length=255)
    session_id: str = Field(min_length=1, max_length=100)
    payload: tuple[EventPayload, ...] = Field(min_length=1, max_length=100)
    timestamp: datetime = Field(default_factory=utc_now)
    metadata: dict[str, str] = Field(default_factory=dict)
    event_id: str | None = None
    branch_name: str | None = None
    branch_root_event_id: str | None = None
    namespace_variables: dict[str, str] = Field(default_factory=dict)
    skip_extraction: bool = True


class EventPage(ImmutableSchema):
    """One page of short-term events."""

    events: tuple[MemoryEvent, ...] = ()
    next_token: str | None = None


MetadataScalar = str | tuple[str, ...] | float | int | datetime


class MemoryRecordDraft(ImmutableSchema):
    """A curated long-term memory record before provider publication."""

    request_identifier: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    namespace: str = Field(min_length=1, max_length=1024)
    content: str = Field(min_length=1, max_length=16_000)
    timestamp: datetime = Field(default_factory=utc_now)
    strategy_id: str | None = Field(default=None, min_length=1, max_length=100)
    metadata: dict[str, MetadataScalar] = Field(default_factory=dict)


class MemoryRecord(ImmutableSchema):
    """A normalized long-term memory record returned by a provider."""

    record_id: str
    content: str
    strategy_id: str
    namespaces: tuple[str, ...]
    created_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)
    score: float | None = None


class MetadataOperator(StrEnum):
    """AgentCore-compatible metadata filter operators."""

    EQUALS = "EQUALS_TO"
    EXISTS = "EXISTS"
    NOT_EXISTS = "NOT_EXISTS"
    BEFORE = "BEFORE"
    AFTER = "AFTER"
    CONTAINS = "CONTAINS"
    GREATER_THAN = "GREATER_THAN"
    GREATER_THAN_OR_EQUALS = "GREATER_THAN_OR_EQUALS"
    LESS_THAN = "LESS_THAN"
    LESS_THAN_OR_EQUALS = "LESS_THAN_OR_EQUALS"


class MetadataFilter(ImmutableSchema):
    """A typed metadata predicate for list and semantic retrieval."""

    key: str = Field(min_length=1, max_length=128)
    operator: MetadataOperator
    value: MetadataScalar | None = None

    @model_validator(mode="after")
    def _operator_value_contract(self) -> MetadataFilter:
        value_free = {MetadataOperator.EXISTS, MetadataOperator.NOT_EXISTS}
        if self.operator in value_free and self.value is not None:
            raise ValueError(f"{self.operator} does not accept a value")
        if self.operator not in value_free and self.value is None:
            raise ValueError(f"{self.operator} requires a value")
        return self


class MemoryAccessContext(ImmutableSchema):
    """Opaque journey/identity references used by injected memory policy.

    This context is correlation and authorization input only. It deliberately
    excludes credentials, tokens, query text, memory content, and raw actor IDs.
    """

    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    tenant_ref: str | None = Field(default=None, min_length=1, max_length=256)
    tenant_scope: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        repr=False,
        description="Opaque tenant namespace segment used only for authorization.",
    )
    actor_scope: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        repr=False,
        description="Opaque actor identifier used only for authorization.",
    )
    session_scope: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        repr=False,
        description="Opaque session identifier used only for authorization.",
    )
    principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    agent_ref: str | None = Field(default=None, min_length=1, max_length=256)
    workload_ref: str | None = Field(default=None, min_length=1, max_length=2048)
    job_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_version: int | None = Field(default=None, ge=1)
    decision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)
    purpose: str | None = Field(default=None, min_length=1, max_length=128)

    def as_event_attributes(self) -> dict[str, str | int]:
        """Return a bounded flat projection safe for events and spans."""

        safe_fields = (
            "journey_id",
            "tenant_ref",
            "principal_ref",
            "agent_ref",
            "workload_ref",
            "job_ref",
            "authority_ref",
            "authority_version",
            "decision_ref",
            "target_ref",
            "purpose",
        )
        return {
            key: value
            for key in safe_fields
            if isinstance((value := getattr(self, key)), (str, int))
        }


class MemoryOperation(StrEnum):
    """Provider-neutral memory operations understood by authorization."""

    CREATE_EVENT = "create_event"
    GET_EVENT = "get_event"
    LIST_EVENTS = "list_events"
    DELETE_EVENT = "delete_event"
    CREATE_RECORDS = "create_records"
    GET_RECORD = "get_record"
    LIST_RECORDS = "list_records"
    RETRIEVE = "retrieve"
    UPDATE_RECORD = "update_record"
    DELETE_RECORD = "delete_record"
    DELETE_RECORDS = "delete_records"
    PUBLISH = "publish"
    INVALIDATE = "invalidate"
    SUPERSEDE = "supersede"


class MemoryResourceType(StrEnum):
    """Authorization resource category without provider coupling."""

    MEMORY = "memory"
    ACTOR = "actor"
    SESSION = "session"
    NAMESPACE = "namespace"
    RECORD = "record"
    REVISION = "revision"


class MemoryAuthorizationRequest(ImmutableSchema):
    """Typed authorization request evaluated before any provider effect.

    Scope values are authorization inputs and must never be copied into logs or
    metrics. ``context`` contains only opaque identity and journey references.
    """

    operation: MemoryOperation
    resource_type: MemoryResourceType
    memory_id: str | None = Field(default=None, min_length=1, max_length=256)
    actor_id: str | None = Field(default=None, min_length=1, max_length=255, repr=False)
    session_id: str | None = Field(default=None, min_length=1, max_length=100, repr=False)
    namespace: str | None = Field(default=None, min_length=1, max_length=1024, repr=False)
    namespace_path: str | None = Field(default=None, min_length=1, max_length=1024, repr=False)
    record_id: str | None = Field(default=None, min_length=1, max_length=256, repr=False)
    logical_id: str | None = Field(default=None, min_length=1, max_length=256, repr=False)
    context: MemoryAccessContext | None = None


class MemoryExtractionJob(ImmutableSchema):
    """Normalized asynchronous AgentCore extraction-job status."""

    job_id: str = Field(min_length=1, max_length=256)
    status: str | None = Field(default=None, min_length=1, max_length=64)
    failure_reason: str | None = Field(default=None, max_length=1024)
    strategy_id: str | None = Field(default=None, min_length=1, max_length=100)
    actor_id: str | None = Field(default=None, min_length=1, max_length=255, repr=False)
    session_id: str | None = Field(default=None, min_length=1, max_length=100, repr=False)
    messages: dict[str, Any] = Field(default_factory=dict)


class MemoryExtractionJobPage(ImmutableSchema):
    """One page of normalized extraction jobs."""

    jobs: tuple[MemoryExtractionJob, ...] = ()
    next_token: str | None = None


class MemoryQuery(ImmutableSchema):
    """A bounded semantic retrieval request."""

    query: str = Field(min_length=1, max_length=10_000)
    namespace: str | None = Field(default=None, min_length=1, max_length=1024)
    namespace_path: str | None = Field(default=None, min_length=1, max_length=1024)
    strategy_id: str | None = Field(default=None, min_length=1, max_length=100)
    top_k: int = Field(default=5, ge=1, le=100)
    filters: tuple[MetadataFilter, ...] = Field(default=(), max_length=5)
    next_token: str | None = None
    max_results: int | None = Field(default=None, ge=1, le=100)
    access_context: MemoryAccessContext | None = None

    @model_validator(mode="after")
    def _single_namespace_selector(self) -> MemoryQuery:
        if self.namespace and self.namespace_path:
            raise ValueError("set namespace or namespace_path, not both")
        return self


class MemoryPage(ImmutableSchema):
    """One provider page of normalized long-term memory records."""

    records: tuple[MemoryRecord, ...] = ()
    next_token: str | None = None


class RecordWriteStatus(StrEnum):
    """Outcome of one record in an AgentCore batch operation."""

    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class RecordWriteResult(ImmutableSchema):
    """Normalized result for a batch record write."""

    record_id: str | None = None
    request_identifier: str | None = None
    status: RecordWriteStatus
    error_code: int | None = None
    error_message: str | None = None


class BatchWriteResult(ImmutableSchema):
    """Normalized result for a long-term record batch."""

    successful: tuple[RecordWriteResult, ...] = ()
    failed: tuple[RecordWriteResult, ...] = ()


class PublicationStatus(StrEnum):
    """Lifecycle of one immutable, versioned publication revision."""

    PENDING = "pending"
    PUBLISHING = "publishing"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    SUPERSEDED = "superseded"
    INVALIDATED = "invalidated"


class MemoryRevision(ImmutableSchema):
    """Append-only revision identity plus mutable publication state."""

    logical_id: str = Field(min_length=1, max_length=256)
    version: int = Field(ge=1)
    draft: MemoryRecordDraft
    status: PublicationStatus = PublicationStatus.PENDING
    provider_record_id: str | None = None
    failure_reason: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime | None = None

    @property
    def key(self) -> tuple[str, int]:
        """Stable ledger key."""
        return (self.logical_id, self.version)
