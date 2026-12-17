"""The usage-outbox stream processor and scheduled recovery: ack only after Firehose accepts a record."""

from __future__ import annotations

import json

from boto3.dynamodb.types import TypeSerializer

from agentic_harness.governance.finops.providers.aws import outbox_processor
from agentic_harness_testing.aws_shapes import shaped

_SERIALIZER = TypeSerializer()


def _raw(values: dict) -> dict:
    return {key: _SERIALIZER.serialize(value) for key, value in values.items()}


def _event() -> dict:
    payload = {
        "event_id": "event-1",
        "kind": "model",
        "service": "amazon-bedrock",
    }
    item = _raw(
        {
            "pk": "usage-outbox#v1#digest",
            "sk": "event",
            "entity_type": "usage-outbox",
            "event_id": "event-1",
            "event_json": json.dumps(payload),
            "status": "pending",
        }
    )
    return {
        "Records": [
            {
                "eventID": "stream-1",
                "eventSource": "aws:dynamodb",
                "dynamodb": {
                    "Keys": {
                        "pk": item["pk"],
                        "sk": item["sk"],
                    },
                    "NewImage": item,
                },
            }
        ]
    }


def test_stream_processor_acknowledges_only_after_firehose_success(monkeypatch) -> None:
    calls = []

    @shaped("dynamodb")
    class DynamoDB:
        def update_item(self, **request):
            calls.append(("ack", request))

    @shaped("firehose")
    class Firehose:
        def put_record(self, **request):
            calls.append(("put", request))

    monkeypatch.setenv("FINOPS_BUDGET_TABLE", "budget")
    monkeypatch.setenv("FINOPS_USAGE_FIREHOSE", "usage")
    monkeypatch.setattr(outbox_processor, "_clients", lambda: (DynamoDB(), Firehose()))

    assert outbox_processor.handler(_event(), None) == {"batchItemFailures": []}
    assert [name for name, _request in calls] == ["put", "ack"]
    assert b'"event_id": "event-1"' in calls[0][1]["Record"]["Data"]
    assert calls[1][1]["ConditionExpression"] == "#status = :pending"
    assert "ttl" not in calls[1][1]["UpdateExpression"]
    assert ":ttl" not in calls[1][1]["ExpressionAttributeValues"]


def test_stream_processor_retries_without_ack_when_firehose_fails(
    monkeypatch,
    capsys,
) -> None:
    @shaped("dynamodb")
    class DynamoDB:
        def update_item(self, **_request):
            raise AssertionError("outbox must not be acknowledged")

    @shaped("firehose")
    class Firehose:
        def put_record(self, **_request):
            raise RuntimeError("delivery unavailable")

    monkeypatch.setenv("FINOPS_BUDGET_TABLE", "budget")
    monkeypatch.setenv("FINOPS_USAGE_FIREHOSE", "usage")
    monkeypatch.setattr(outbox_processor, "_clients", lambda: (DynamoDB(), Firehose()))

    assert outbox_processor.handler(_event(), None) == {
        "batchItemFailures": [{"itemIdentifier": "stream-1"}]
    }
    failure = json.loads(capsys.readouterr().out)
    assert failure == {
        "error_type": "RuntimeError",
        "event": "finops.usage_outbox.delivery_failed",
        "event_id": "event-1",
    }


def test_scheduled_recovery_attempts_every_pending_item_before_failing(
    monkeypatch,
    capsys,
) -> None:
    items = []
    for event_id in ("event-1", "event-2"):
        payload = {
            "event_id": event_id,
            "kind": "model",
            "service": "amazon-bedrock",
        }
        items.append(
            _raw(
                {
                    "pk": f"usage-outbox#v1#{event_id}",
                    "sk": "event",
                    "entity_type": "usage-outbox",
                    "event_id": event_id,
                    "event_json": json.dumps(payload),
                    "status": "pending",
                }
            )
        )

    calls = []

    @shaped("dynamodb")
    class DynamoDB:
        def query(self, **_request):
            return {"Items": items}

        def update_item(self, **request):
            calls.append(("ack", request["Key"]["pk"]["S"]))

    @shaped("firehose")
    class Firehose:
        def put_record(self, **request):
            event_id = json.loads(request["Record"]["Data"])["event_id"]
            calls.append(("put", event_id))
            if event_id == "event-1":
                raise RuntimeError("delivery unavailable")

    monkeypatch.setenv("FINOPS_BUDGET_TABLE", "budget")
    monkeypatch.setenv("FINOPS_USAGE_FIREHOSE", "usage")
    monkeypatch.setattr(outbox_processor, "_clients", lambda: (DynamoDB(), Firehose()))

    try:
        outbox_processor.handler({}, None)
    except RuntimeError as error:
        assert "1 durable FinOps usage record" in str(error)
    else:
        raise AssertionError("scheduled recovery must surface pending failures")

    assert calls == [
        ("put", "event-1"),
        ("put", "event-2"),
        ("ack", "usage-outbox#v1#event-2"),
    ]
    failure = json.loads(capsys.readouterr().out)
    assert failure["event_id"] == "event-1"


def test_scheduled_recovery_paginates_past_repeatedly_failing_first_page(
    monkeypatch,
) -> None:
    first = _raw(
        {
            "pk": "usage-outbox#v1#first",
            "sk": "event",
            "entity_type": "usage-outbox",
            "event_id": "first",
            "event_json": json.dumps({"event_id": "first"}),
            "status": "pending",
        }
    )
    second = _raw(
        {
            "pk": "usage-outbox#v1#second",
            "sk": "event",
            "entity_type": "usage-outbox",
            "event_id": "second",
            "event_json": json.dumps({"event_id": "second"}),
            "status": "pending",
        }
    )
    pages = [
        {"Items": [first], "LastEvaluatedKey": {"pk": first["pk"], "sk": first["sk"]}},
        {"Items": [second]},
    ]
    requests = []
    delivered = []

    @shaped("dynamodb")
    class DynamoDB:
        def query(self, **request):
            requests.append(request)
            return pages[len(requests) - 1]

        def update_item(self, **_request):
            return None

    @shaped("firehose")
    class Firehose:
        def put_record(self, **request):
            delivered.append(json.loads(request["Record"]["Data"])["event_id"])

    monkeypatch.setenv("FINOPS_BUDGET_TABLE", "budget")
    monkeypatch.setenv("FINOPS_USAGE_FIREHOSE", "usage")
    monkeypatch.setattr(outbox_processor, "_clients", lambda: (DynamoDB(), Firehose()))

    assert outbox_processor.handler({}, None) == {"batchItemFailures": []}
    assert delivered == ["first", "second"]
    assert requests[1]["ExclusiveStartKey"] == pages[0]["LastEvaluatedKey"]


def test_scheduled_recovery_is_incremental_and_bounded(monkeypatch) -> None:
    pages = []
    for page_number in range(3):
        item = _raw(
            {
                "pk": f"usage-outbox#v1#event-{page_number}",
                "sk": "event",
                "entity_type": "usage-outbox",
                "event_id": f"event-{page_number}",
                "event_json": json.dumps({"event_id": f"event-{page_number}"}),
                "status": "pending",
            }
        )
        page = {"Items": [item]}
        if page_number < 2:
            page["LastEvaluatedKey"] = {"pk": item["pk"], "sk": item["sk"]}
        pages.append(page)

    calls = []

    @shaped("dynamodb")
    class DynamoDB:
        def query(self, **request):
            calls.append(("query", request["Limit"]))
            return pages[len([entry for entry in calls if entry[0] == "query"]) - 1]

        def update_item(self, **request):
            calls.append(("ack", request["Key"]["pk"]["S"]))

    @shaped("firehose")
    class Firehose:
        def put_record(self, **request):
            calls.append(("put", json.loads(request["Record"]["Data"])["event_id"]))

    monkeypatch.setenv("FINOPS_BUDGET_TABLE", "budget")
    monkeypatch.setenv("FINOPS_USAGE_FIREHOSE", "usage")
    monkeypatch.setenv("FINOPS_OUTBOX_SWEEP_MAX_RECORDS", "2")
    monkeypatch.setattr(outbox_processor, "_clients", lambda: (DynamoDB(), Firehose()))

    assert outbox_processor.handler({}, None) == {"batchItemFailures": []}
    assert calls == [
        ("query", 2),
        ("put", "event-0"),
        ("ack", "usage-outbox#v1#event-0"),
        ("query", 1),
        ("put", "event-1"),
        ("ack", "usage-outbox#v1#event-1"),
    ]
