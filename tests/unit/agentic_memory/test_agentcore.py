"""Injected-client AgentCore adapter, serializers, and typed errors."""

from datetime import UTC, datetime

import pytest
from botocore.session import Session
from botocore.validate import ParamValidator

from agentic_harness.execution.memory import (
    AgentCoreMemoryControl,
    AgentCoreMemoryStore,
    EventPayload,
    MemoryEvent,
    MemoryProviderError,
    MemoryQuery,
    MemoryRecordDraft,
    MemoryResourceSpec,
    MemoryThrottledError,
    MemoryValidationError,
    MetadataFilter,
    MetadataOperator,
    SemanticMemoryStrategySpec,
    serialize_event,
    serialize_record,
    serialize_retrieval,
)
from agentic_harness.shared.config import AwsEnvironment
from agentic_harness_testing.aws_shapes import shaped

NOW = datetime(2026, 1, 1, tzinfo=UTC)
MEMORY_ID = "ReusableMemory-a1b2c3d4e5"


def _assert_valid(operation: str, request: dict) -> None:
    service = Session().get_service_model("bedrock-agentcore")
    report = ParamValidator().validate(request, service.operation_model(operation).input_shape)
    assert not report.has_errors(), report.generate_report()


def test_data_plane_serializers_match_installed_botocore_shapes():
    event = MemoryEvent(
        actor_id="tenant-a/user-1",
        session_id="session-1",
        timestamp=NOW,
        payload=(EventPayload(json_content={"event_type": "reviewed"}),),
        metadata={"source": "unit-test"},
    )
    _assert_valid("CreateEvent", serialize_event(event, MEMORY_ID))
    blob_event = event.model_copy(
        update={"payload": (EventPayload(blob={"opaque": ["provider", "document"]}),)}
    )
    _assert_valid("CreateEvent", serialize_event(blob_event, MEMORY_ID))

    draft = MemoryRecordDraft(
        request_identifier="logical_1_v1",
        namespace="/tenants/tenant-a/facts",
        content="A verified fact",
        timestamp=NOW,
        strategy_id="semantic-strategy",
        metadata={
            "approval_status": "confirmed",
            "confidence": 0.9,
            "labels": ("verified", "human-reviewed"),
            "reviewed_at": NOW,
        },
    )
    _assert_valid(
        "BatchCreateMemoryRecords",
        {
            "memoryId": MEMORY_ID,
            "records": [serialize_record(draft)],
            "clientToken": "12345678-1234-5678-1234-567812345678",
        },
    )

    query = MemoryQuery(
        query="verified fact",
        namespace="/tenants/tenant-a/facts",
        strategy_id="semantic-strategy",
        top_k=5,
        filters=(
            MetadataFilter(
                key="approval_status",
                operator=MetadataOperator.EQUALS,
                value="confirmed",
            ),
        ),
    )
    _assert_valid("RetrieveMemoryRecords", serialize_retrieval(query, MEMORY_ID))


@shaped("bedrock-agentcore")
class RecordingClient:
    """Shape-checked fake AgentCore data client that records Memory calls."""

    def __init__(self):
        self.calls = []

    def create_event(self, **request):
        self.calls.append(("create_event", request))
        return {
            "event": {
                **request,
                "eventId": "1#abcdef",
            }
        }

    def batch_create_memory_records(self, **request):
        self.calls.append(("batch_create_memory_records", request))
        return {
            "successfulRecords": [
                {
                    "memoryRecordId": "mem-" + "a" * 36,
                    "requestIdentifier": request["records"][0]["requestIdentifier"],
                    "status": "SUCCEEDED",
                }
            ],
            "failedRecords": [],
        }

    def batch_delete_memory_records(self, **request):
        self.calls.append(("batch_delete_memory_records", request))
        return {
            "successfulRecords": [
                {
                    "memoryRecordId": record["memoryRecordId"],
                    "status": "SUCCEEDED",
                }
                for record in request["records"]
            ],
            "failedRecords": [],
        }

    def list_memory_extraction_jobs(self, **request):
        self.calls.append(("list_memory_extraction_jobs", request))
        return {
            "extractionJobs": [
                {
                    "jobId": "job-1",
                    "status": "COMPLETED",
                    "strategyId": "facts",
                    "actorId": "private-actor",
                    "sessionId": "private-session",
                }
            ],
            "nextToken": "next",
        }


def test_store_reuses_injected_client_and_emits_content_free_hooks():
    client = RecordingClient()
    events = []
    spans = []

    class Span:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    store = AgentCoreMemoryStore(
        MEMORY_ID,
        client=client,
        on_event=lambda event, **fields: events.append((event, fields)),
        span=lambda name, **fields: spans.append((name, fields)) or Span(),
    )
    created = store.create_event(
        MemoryEvent(
            actor_id="actor-1",
            session_id="session-1",
            timestamp=NOW,
            payload=(EventPayload(text="secret content", role="USER"),),
        )
    )
    result = store.create_records(
        (
            MemoryRecordDraft(
                request_identifier="request_1",
                namespace="/shared/facts",
                content="private record",
                timestamp=NOW,
            ),
        )
    )

    assert created.event_id == "1#abcdef"
    assert result.successful[0].record_id == "mem-" + "a" * 36
    assert [operation for operation, _ in client.calls] == [
        "create_event",
        "batch_create_memory_records",
    ]
    hook_text = repr((events, spans))
    assert "secret content" not in hook_text
    assert "private record" not in hook_text
    assert "actor-1" not in hook_text


def test_lazy_clients_are_created_only_on_first_operation():
    calls = []
    client = RecordingClient()

    def factory(service, region):
        calls.append((service, region))
        return client

    store = AgentCoreMemoryStore(
        MEMORY_ID,
        region_name="us-east-1",
        client_factory=factory,
    )
    assert calls == []
    store.create_records(
        (
            MemoryRecordDraft(
                request_identifier="request_1",
                namespace="/shared/facts",
                content="fact",
                timestamp=NOW,
            ),
        )
    )
    assert calls == [("bedrock-agentcore", "us-east-1")]


def test_store_accepts_shared_aws_environment_and_preserves_factory_contract():
    calls = []
    client = RecordingClient()
    environment = AwsEnvironment(
        region="eu-west-1",
        endpoint_url="https://localstack:4566",
    )

    def factory(service, region):
        calls.append((service, region))
        return client

    store = AgentCoreMemoryStore(
        MEMORY_ID,
        region_name=environment,
        client_factory=factory,
    )
    assert store._client_kwargs == {
        "region_name": "eu-west-1",
        "endpoint_url": "https://localstack:4566",
    }
    store.create_records(
        (
            MemoryRecordDraft(
                request_identifier="request_1",
                namespace="/shared/facts",
                content="fact",
                timestamp=NOW,
            ),
        )
    )
    assert calls == [("bedrock-agentcore", "eu-west-1")]


def test_provider_errors_are_typed_without_leaking_provider_message():
    class ProviderError(Exception):
        response = {
            "Error": {
                "Code": "ThrottlingException",
                "Message": "sensitive provider detail",
            }
        }

    @shaped("bedrock-agentcore")
    class BrokenClient:
        def retrieve_memory_records(self, **_request):
            raise ProviderError("sensitive provider detail")

    store = AgentCoreMemoryStore(MEMORY_ID, client=BrokenClient())
    with pytest.raises(MemoryThrottledError) as caught:
        store.retrieve(MemoryQuery(query="secret query"))
    assert caught.value.retryable
    assert "sensitive" not in str(caught.value)
    assert "secret query" not in str(caught.value)


@pytest.mark.parametrize("code", ["ThrottledException", "ThrottlingException"])
def test_current_and_legacy_throttling_codes_are_retryable(code):
    class ProviderError(Exception):
        response = {"Error": {"Code": code, "Message": "provider detail"}}

    @shaped("bedrock-agentcore")
    class BrokenClient:
        def retrieve_memory_records(self, **_request):
            raise ProviderError("provider detail")

    store = AgentCoreMemoryStore(MEMORY_ID, client=BrokenClient())

    with pytest.raises(MemoryThrottledError) as caught:
        store.retrieve(MemoryQuery(query="bounded query"))

    assert caught.value.code == code
    assert caught.value.retryable is True


def test_current_service_error_is_typed_retryable():
    class ProviderError(Exception):
        response = {"Error": {"Code": "ServiceException", "Message": "provider detail"}}

    @shaped("bedrock-agentcore")
    class BrokenClient:
        def retrieve_memory_records(self, **_request):
            raise ProviderError("provider detail")

    store = AgentCoreMemoryStore(MEMORY_ID, client=BrokenClient())

    with pytest.raises(MemoryProviderError) as caught:
        store.retrieve(MemoryQuery(query="bounded query"))

    assert type(caught.value) is MemoryProviderError
    assert caught.value.code == "ServiceException"
    assert caught.value.retryable is True


def test_current_invalid_input_error_is_validation_and_not_retryable():
    class ProviderError(Exception):
        response = {"Error": {"Code": "InvalidInputException", "Message": "provider detail"}}

    @shaped("bedrock-agentcore")
    class BrokenClient:
        def retrieve_memory_records(self, **_request):
            raise ProviderError("provider detail")

    store = AgentCoreMemoryStore(MEMORY_ID, client=BrokenClient())

    with pytest.raises(MemoryValidationError) as caught:
        store.retrieve(MemoryQuery(query="bounded query"))

    assert caught.value.code == "InvalidInputException"
    assert caught.value.retryable is False


def test_batch_delete_and_extraction_jobs_are_typed_and_provider_valid():
    client = RecordingClient()
    store = AgentCoreMemoryStore(MEMORY_ID, client=client)

    result = store.delete_records(
        (
            ("mem-" + "a" * 36, "/tenants/tenant-a/facts"),
            ("mem-" + "b" * 36, None),
        )
    )
    jobs = store.list_extraction_jobs(strategy_id="facts")

    delete_request = client.calls[0][1]
    _assert_valid("BatchDeleteMemoryRecords", delete_request)
    assert len(result.successful) == 2
    assert jobs.jobs[0].job_id == "job-1"
    assert jobs.jobs[0].status == "COMPLETED"
    assert jobs.next_token == "next"


def test_control_adapter_uses_resource_serializer_with_injected_client():
    @shaped("bedrock-agentcore-control")
    class ControlClient:
        request = None

        def create_memory(self, **request):
            self.request = request
            return {"memory": {"id": MEMORY_ID}}

    client = ControlClient()
    control = AgentCoreMemoryControl(client=client)
    response = control.create_memory(
        MemoryResourceSpec(
            name="ReusableMemory",
            event_expiry_days=7,
            strategies=(SemanticMemoryStrategySpec(name="facts", namespaces=("/shared/facts",)),),
        )
    )
    assert response["memory"]["id"] == MEMORY_ID
    assert client.request["memoryStrategies"][0]["semanticMemoryStrategy"]["name"] == "facts"


def test_control_adapter_gets_and_deletes_exact_resource():
    @shaped("bedrock-agentcore-control")
    class ControlClient:
        calls = []

        def get_memory(self, **request):
            self.calls.append(("get_memory", request))
            return {"memory": {"id": request["memoryId"], "status": "ACTIVE"}}

        def delete_memory(self, **request):
            self.calls.append(("delete_memory", request))
            return {"memoryId": request["memoryId"], "status": "DELETING"}

    client = ControlClient()
    control = AgentCoreMemoryControl(client=client)

    assert control.get_memory(MEMORY_ID)["memory"]["status"] == "ACTIVE"
    assert control.delete_memory(MEMORY_ID, client_token="bounded-token") is True
    assert client.calls == [
        ("get_memory", {"memoryId": MEMORY_ID}),
        (
            "delete_memory",
            {"memoryId": MEMORY_ID, "clientToken": "bounded-token"},
        ),
    ]
