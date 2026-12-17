"""Amazon Bedrock AgentCore Memory data- and control-plane adapters."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from agentic_harness.execution.memory.contracts.models import (
    BatchWriteResult,
    ConversationRole,
    EventPage,
    EventPayload,
    MemoryEvent,
    MemoryExtractionJob,
    MemoryExtractionJobPage,
    MemoryPage,
    MemoryQuery,
    MemoryRecord,
    MemoryRecordDraft,
    MetadataFilter,
    RecordWriteResult,
    RecordWriteStatus,
)
from agentic_harness.execution.memory.contracts.ports import (
    EventHook,
    SpanHook,
    noop_event,
    noop_span,
)
from agentic_harness.execution.memory.errors import (
    MemoryAccessDeniedError,
    MemoryConflictError,
    MemoryNotFoundError,
    MemoryProviderError,
    MemoryThrottledError,
    MemoryValidationError,
)
from agentic_harness.execution.memory.providers.agentcore.resources import (
    MemoryResourceSpec,
    serialize_memory_resource,
)
from agentic_harness.shared.config import AwsEnvironment, as_region, client_kwargs

AwsTarget = str | AwsEnvironment | None
ClientFactory = Callable[[str, str | None], Any]


def _error_code(error: Exception) -> str | None:
    response = getattr(error, "response", None)
    if isinstance(response, dict):
        return response.get("Error", {}).get("Code")
    return None


def _provider_error(error: Exception, operation: str) -> MemoryProviderError:
    code = _error_code(error)
    message = f"AgentCore Memory operation {operation} failed"
    kwargs = {"operation": operation, "code": code}
    if code in {"ThrottledException", "ThrottlingException", "TooManyRequestsException"}:
        return MemoryThrottledError(message, retryable=True, **kwargs)
    if code in {"AccessDeniedException", "UnauthorizedException"}:
        return MemoryAccessDeniedError(message, **kwargs)
    if code in {"ResourceNotFoundException", "NotFoundException"}:
        return MemoryNotFoundError(message, **kwargs)
    if code in {"ConflictException", "ConditionalCheckFailedException"}:
        return MemoryConflictError(message, **kwargs)
    if code in {"InvalidInputException", "ValidationException", "BadRequestException"}:
        return MemoryValidationError(message, **kwargs)
    retryable = code in {
        "InternalServerException",
        "ServiceException",
        "ServiceUnavailableException",
    }
    return MemoryProviderError(message, retryable=retryable, **kwargs)


def _metadata_value(value: Any, *, event: bool = False) -> dict[str, Any]:
    if event:
        return {"stringValue": str(value)}
    if isinstance(value, datetime):
        return {"dateTimeValue": value}
    if isinstance(value, (tuple, list)):
        return {"stringListValue": [str(item) for item in value]}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {"numberValue": float(value)}
    return {"stringValue": str(value)}


def serialize_record_metadata(metadata: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Encode record metadata into AgentCore's tagged-union shape."""
    return {
        str(key): _metadata_value(value) for key, value in metadata.items() if value is not None
    }


def _decode_metadata(metadata: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    decoded: dict[str, Any] = {}
    for key, tagged in (metadata or {}).items():
        for member in ("stringValue", "stringListValue", "numberValue", "dateTimeValue"):
            if member in tagged:
                value = tagged[member]
                decoded[key] = tuple(value) if member == "stringListValue" else value
                break
    return decoded


def _serialize_event_payload(payload: EventPayload) -> dict[str, Any]:
    if payload.text is not None:
        return {
            "conversational": {
                "content": {"text": payload.text},
                "role": (payload.role or ConversationRole.OTHER).value,
            }
        }
    if payload.json_content is not None:
        return {"json": {"content": payload.json_content}}
    return {"blob": payload.blob}


def serialize_event(event: MemoryEvent, memory_id: str) -> dict[str, Any]:
    """Serialize an exact boto3 ``create_event`` request."""
    request: dict[str, Any] = {
        "memoryId": memory_id,
        "actorId": event.actor_id,
        "sessionId": event.session_id,
        "eventTimestamp": event.timestamp,
        "payload": [_serialize_event_payload(payload) for payload in event.payload],
    }
    if event.metadata:
        request["metadata"] = {
            key: _metadata_value(value, event=True) for key, value in event.metadata.items()
        }
    if event.skip_extraction:
        request["extractionMode"] = "SKIP"
    elif event.namespace_variables:
        request["extractionConfig"] = {
            "namespaceVariables": dict(event.namespace_variables),
        }
    if event.branch_name:
        branch: dict[str, Any] = {"name": event.branch_name}
        if event.branch_root_event_id:
            branch["rootEventId"] = event.branch_root_event_id
        request["branch"] = branch
    return request


def serialize_record(draft: MemoryRecordDraft) -> dict[str, Any]:
    """Serialize one exact ``BatchCreateMemoryRecords`` record."""
    record: dict[str, Any] = {
        "requestIdentifier": draft.request_identifier,
        "namespaces": [draft.namespace],
        "content": {"text": draft.content},
        "timestamp": draft.timestamp,
    }
    if draft.strategy_id is not None:
        record["memoryStrategyId"] = draft.strategy_id
    if draft.metadata:
        record["metadata"] = serialize_record_metadata(draft.metadata)
    return record


def _serialize_filter(predicate: MetadataFilter) -> dict[str, Any]:
    result: dict[str, Any] = {
        "left": {"metadataKey": predicate.key},
        "operator": predicate.operator.value,
    }
    if predicate.value is not None:
        result["right"] = {"metadataValue": _metadata_value(predicate.value)}
    return result


def serialize_retrieval(query: MemoryQuery, memory_id: str) -> dict[str, Any]:
    """Serialize an exact boto3 ``retrieve_memory_records`` request."""
    criteria: dict[str, Any] = {"searchQuery": query.query, "topK": query.top_k}
    if query.strategy_id:
        criteria["memoryStrategyId"] = query.strategy_id
    if query.filters:
        criteria["metadataFilters"] = [_serialize_filter(item) for item in query.filters]
    request: dict[str, Any] = {"memoryId": memory_id, "searchCriteria": criteria}
    if query.namespace:
        request["namespace"] = query.namespace
    if query.namespace_path:
        request["namespacePath"] = query.namespace_path
    if query.next_token:
        request["nextToken"] = query.next_token
    if query.max_results:
        request["maxResults"] = query.max_results
    return request


def _parse_event(raw: dict[str, Any]) -> MemoryEvent:
    payloads: list[EventPayload] = []
    for item in raw.get("payload", ()):
        if "conversational" in item:
            value = item["conversational"]
            payloads.append(
                EventPayload(
                    text=value.get("content", {}).get("text"),
                    role=value.get("role", "OTHER"),
                )
            )
        elif "json" in item:
            payloads.append(EventPayload(json_content=item["json"].get("content", {})))
        elif "blob" in item:
            payloads.append(EventPayload(blob=item["blob"]))
    branch = raw.get("branch") or {}
    return MemoryEvent(
        actor_id=raw["actorId"],
        session_id=raw["sessionId"],
        event_id=raw.get("eventId"),
        timestamp=raw["eventTimestamp"],
        payload=tuple(payloads),
        metadata={
            key: str(value.get("stringValue", "")) for key, value in raw.get("metadata", {}).items()
        },
        branch_name=branch.get("name"),
        branch_root_event_id=branch.get("rootEventId"),
    )


def _parse_record(raw: dict[str, Any]) -> MemoryRecord:
    return MemoryRecord(
        record_id=str(raw.get("memoryRecordId") or raw.get("recordId") or ""),
        content=raw.get("content", {}).get("text", ""),
        strategy_id=str(raw.get("memoryStrategyId") or ""),
        namespaces=tuple(raw.get("namespaces", ())),
        created_at=raw.get("createdAt") or raw.get("timestamp") or datetime.now(UTC),
        metadata=_decode_metadata(raw.get("metadata")),
        score=raw.get("score"),
    )


def _parse_batch(response: dict[str, Any]) -> BatchWriteResult:
    def parse(items: Iterable[dict[str, Any]]) -> tuple[RecordWriteResult, ...]:
        return tuple(
            RecordWriteResult(
                record_id=item.get("memoryRecordId"),
                request_identifier=item.get("requestIdentifier"),
                status=RecordWriteStatus(item.get("status", "FAILED")),
                error_code=item.get("errorCode"),
                error_message=item.get("errorMessage"),
            )
            for item in items
        )

    return BatchWriteResult(
        successful=parse(response.get("successfulRecords", ())),
        failed=parse(response.get("failedRecords", ())),
    )


def _parse_extraction_job(raw: dict[str, Any]) -> MemoryExtractionJob:
    return MemoryExtractionJob(
        job_id=str(raw.get("jobId") or raw.get("jobID") or ""),
        status=raw.get("status"),
        failure_reason=raw.get("failureReason"),
        strategy_id=raw.get("strategyId"),
        actor_id=raw.get("actorId"),
        session_id=raw.get("sessionId"),
        messages=dict(raw.get("messages") or {}),
    )


class _AgentCoreAdapter:
    """Shared lazy-client and privacy-conscious observability behavior."""

    service_name: str

    def __init__(
        self,
        *,
        region_name: AwsTarget,
        client: Any | None,
        client_factory: ClientFactory | None,
        on_event: EventHook | None,
        span: SpanHook | None,
    ) -> None:
        self._environment = region_name
        self._region_name = as_region(region_name) if region_name is not None else None
        self._client_kwargs = client_kwargs(region_name) if region_name is not None else {}
        self._client_value = client
        self._client_factory = client_factory
        self._on_event = on_event or noop_event
        self._span = span or noop_span

    def _client(self) -> Any:
        if self._client_value is None:
            if self._client_factory is not None:
                self._client_value = self._client_factory(self.service_name, self._region_name)
            elif self._environment is not None:
                from agentic_harness.shared.aws import client

                self._client_value = client(self.service_name, self._environment)
            else:
                import boto3

                self._client_value = boto3.client(self.service_name, **self._client_kwargs)
        return self._client_value

    def _call(self, operation: str, request: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        try:
            with self._span("memory.provider", operation=operation):
                response = getattr(self._client(), operation)(**request)
            self._on_event(
                "memory_provider_operation",
                operation=operation,
                status="success",
                duration_ms=round((time.monotonic() - started) * 1000, 3),
            )
            return response
        except Exception as error:
            translated = (
                error
                if isinstance(error, MemoryProviderError)
                else _provider_error(error, operation)
            )
            self._on_event(
                "memory_provider_operation",
                operation=operation,
                status="failure",
                duration_ms=round((time.monotonic() - started) * 1000, 3),
                error_type=type(translated).__name__,
                retryable=translated.retryable,
            )
            raise translated from error


class AgentCoreMemoryStore(_AgentCoreAdapter):
    """Production data-plane adapter for one AgentCore Memory resource."""

    service_name = "bedrock-agentcore"

    def __init__(
        self,
        memory_id: str,
        *,
        region_name: AwsTarget = None,
        client: Any | None = None,
        client_factory: ClientFactory | None = None,
        on_event: EventHook | None = None,
        span: SpanHook | None = None,
    ) -> None:
        if not memory_id:
            raise ValueError("memory_id is required")
        self.memory_id = memory_id
        super().__init__(
            region_name=region_name,
            client=client,
            client_factory=client_factory,
            on_event=on_event,
            span=span,
        )

    def create_event(self, event: MemoryEvent) -> MemoryEvent:
        request = serialize_event(event, self.memory_id)
        response = self._call("create_event", request)
        raw = {
            "actorId": event.actor_id,
            "sessionId": event.session_id,
            "eventTimestamp": event.timestamp,
            "payload": request["payload"],
            "metadata": request.get("metadata", {}),
            **(response.get("event") or {}),
        }
        return _parse_event(raw)

    def get_event(self, actor_id: str, session_id: str, event_id: str) -> MemoryEvent | None:
        try:
            response = self._call(
                "get_event",
                {
                    "memoryId": self.memory_id,
                    "actorId": actor_id,
                    "sessionId": session_id,
                    "eventId": event_id,
                },
            )
        except MemoryNotFoundError:
            return None
        return _parse_event(response["event"])

    def list_events(
        self,
        actor_id: str,
        session_id: str,
        *,
        max_results: int = 100,
        next_token: str | None = None,
        include_payloads: bool = True,
    ) -> EventPage:
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "actorId": actor_id,
            "sessionId": session_id,
            "maxResults": max_results,
            "includePayloads": include_payloads,
        }
        if next_token:
            request["nextToken"] = next_token
        response = self._call("list_events", request)
        return EventPage(
            events=tuple(_parse_event(event) for event in response.get("events", ())),
            next_token=response.get("nextToken"),
        )

    def delete_event(self, actor_id: str, session_id: str, event_id: str) -> bool:
        try:
            self._call(
                "delete_event",
                {
                    "memoryId": self.memory_id,
                    "actorId": actor_id,
                    "sessionId": session_id,
                    "eventId": event_id,
                },
            )
        except MemoryNotFoundError:
            return False
        return True

    def create_records(
        self,
        records: Iterable[MemoryRecordDraft],
        *,
        client_token: str | None = None,
    ) -> BatchWriteResult:
        materialized = tuple(records)
        if not 1 <= len(materialized) <= 100:
            raise ValueError("create_records requires 1 to 100 records")
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "records": [serialize_record(record) for record in materialized],
        }
        if client_token:
            request["clientToken"] = client_token
        return _parse_batch(self._call("batch_create_memory_records", request))

    def get_record(self, record_id: str, *, namespace: str | None = None) -> MemoryRecord | None:
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "memoryRecordId": record_id,
        }
        if namespace:
            request["namespace"] = namespace
        try:
            response = self._call("get_memory_record", request)
        except MemoryNotFoundError:
            return None
        return _parse_record(response["memoryRecord"])

    def list_records(
        self,
        *,
        namespace: str | None = None,
        namespace_path: str | None = None,
        strategy_id: str | None = None,
        max_results: int = 100,
        next_token: str | None = None,
    ) -> MemoryPage:
        if namespace and namespace_path:
            raise ValueError("set namespace or namespace_path, not both")
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "maxResults": max_results,
        }
        if namespace:
            request["namespace"] = namespace
        if namespace_path:
            request["namespacePath"] = namespace_path
        if strategy_id:
            request["memoryStrategyId"] = strategy_id
        if next_token:
            request["nextToken"] = next_token
        response = self._call("list_memory_records", request)
        return MemoryPage(
            records=tuple(
                _parse_record(record) for record in response.get("memoryRecordSummaries", ())
            ),
            next_token=response.get("nextToken"),
        )

    def retrieve(self, query: MemoryQuery) -> MemoryPage:
        response = self._call(
            "retrieve_memory_records",
            serialize_retrieval(query, self.memory_id),
        )
        return MemoryPage(
            records=tuple(
                _parse_record(record) for record in response.get("memoryRecordSummaries", ())
            ),
            next_token=response.get("nextToken"),
        )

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
        record: dict[str, Any] = {"memoryRecordId": record_id, "timestamp": timestamp}
        if content is not None:
            record["content"] = {"text": content}
        if namespace is not None:
            record["namespaces"] = [namespace]
        if source_namespace is not None:
            record["sourceNamespaces"] = [source_namespace]
        if strategy_id is not None:
            record["memoryStrategyId"] = strategy_id
        if metadata:
            record["metadata"] = serialize_record_metadata(metadata)
        response = self._call(
            "batch_update_memory_records",
            {"memoryId": self.memory_id, "records": [record]},
        )
        return _parse_batch(response)

    def delete_record(self, record_id: str, *, namespace: str | None = None) -> bool:
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "memoryRecordId": record_id,
        }
        if namespace:
            request["namespace"] = namespace
        try:
            self._call("delete_memory_record", request)
        except MemoryNotFoundError:
            return False
        return True

    def delete_records(
        self,
        records: Iterable[tuple[str, str | None]],
    ) -> BatchWriteResult:
        materialized = tuple(records)
        if not 1 <= len(materialized) <= 100:
            raise ValueError("delete_records requires 1 to 100 records")
        request_records: list[dict[str, Any]] = []
        for record_id, namespace in materialized:
            record: dict[str, Any] = {"memoryRecordId": record_id}
            if namespace:
                record["namespace"] = namespace
            request_records.append(record)
        return _parse_batch(
            self._call(
                "batch_delete_memory_records",
                {"memoryId": self.memory_id, "records": request_records},
            )
        )

    def start_extraction_job(self, job_id: str, *, client_token: str | None = None) -> str:
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "extractionJob": {"jobId": job_id},
        }
        if client_token:
            request["clientToken"] = client_token
        return str(self._call("start_memory_extraction_job", request)["jobId"])

    def list_extraction_jobs(
        self,
        *,
        max_results: int = 50,
        next_token: str | None = None,
        strategy_id: str | None = None,
        actor_id: str | None = None,
        session_id: str | None = None,
        status: str | None = None,
    ) -> MemoryExtractionJobPage:
        request: dict[str, Any] = {
            "memoryId": self.memory_id,
            "maxResults": max_results,
        }
        filter_value = {
            key: value
            for key, value in {
                "strategyId": strategy_id,
                "actorId": actor_id,
                "sessionId": session_id,
                "status": status,
            }.items()
            if value is not None
        }
        if filter_value:
            request["filter"] = filter_value
        if next_token:
            request["nextToken"] = next_token
        response = self._call("list_memory_extraction_jobs", request)
        return MemoryExtractionJobPage(
            jobs=tuple(
                _parse_extraction_job(job)
                for job in response.get("extractionJobs", response.get("jobs", ()))
            ),
            next_token=response.get("nextToken"),
        )


class AgentCoreMemoryControl(_AgentCoreAdapter):
    """Lazy control-plane adapter for AgentCore Memory resources."""

    service_name = "bedrock-agentcore-control"

    def __init__(
        self,
        *,
        region_name: AwsTarget = None,
        client: Any | None = None,
        client_factory: ClientFactory | None = None,
        on_event: EventHook | None = None,
        span: SpanHook | None = None,
    ) -> None:
        super().__init__(
            region_name=region_name,
            client=client,
            client_factory=client_factory,
            on_event=on_event,
            span=span,
        )

    def create_memory(self, spec: MemoryResourceSpec) -> dict[str, Any]:
        """Create a resource from a validated first-class specification."""
        return self._call("create_memory", serialize_memory_resource(spec))

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        """Get a resource, returning ``None`` when it no longer exists."""
        if not memory_id:
            raise ValueError("memory_id is required")
        try:
            return self._call("get_memory", {"memoryId": memory_id})
        except MemoryNotFoundError:
            return None

    def delete_memory(self, memory_id: str, *, client_token: str | None = None) -> bool:
        """Delete a resource, returning false when it is already absent."""
        if not memory_id:
            raise ValueError("memory_id is required")
        request: dict[str, Any] = {"memoryId": memory_id}
        if client_token:
            request["clientToken"] = client_token
        try:
            self._call("delete_memory", request)
        except MemoryNotFoundError:
            return False
        return True
