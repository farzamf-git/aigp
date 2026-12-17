"""Dependency-light DynamoDB Streams processor for durable FinOps usage facts.

The deployment packager installs this file as ``index.py``. It intentionally
depends only on the Python standard library and the boto3/botocore versions in
the Lambda managed runtime.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import boto3
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

_DESERIALIZER = TypeDeserializer()
_DYNAMODB = None
_FIREHOSE = None


def _clients():
    global _DYNAMODB, _FIREHOSE
    if _DYNAMODB is None:
        _DYNAMODB = boto3.client("dynamodb")
    if _FIREHOSE is None:
        _FIREHOSE = boto3.client("firehose")
    return _DYNAMODB, _FIREHOSE


def _deserialize(value: dict[str, Any]) -> dict[str, Any]:
    return {key: _DESERIALIZER.deserialize(item) for key, item in value.items()}


def _validate_payload(item: dict[str, Any]) -> bytes:
    event_id = str(item.get("event_id") or "")
    payload = str(item.get("event_json") or "")
    if not event_id or not payload:
        raise ValueError("usage outbox item is missing event_id or event_json")
    parsed = json.loads(payload)
    if not isinstance(parsed, dict) or parsed.get("event_id") != event_id:
        raise ValueError("usage outbox event_id does not match its payload")
    encoded = (payload + "\n").encode("utf-8")
    if len(encoded) > 1_000_000:
        raise ValueError("usage outbox payload exceeds Firehose PutRecord limit")
    return encoded


def _acknowledge(dynamodb, *, table_name: str, key: dict[str, Any]) -> None:
    delivered_at = datetime.now(UTC)
    try:
        dynamodb.update_item(
            TableName=table_name,
            Key=key,
            UpdateExpression=(
                "SET #status = :delivered, delivered_at = :delivered_at "
                "REMOVE gsi2pk, gsi2sk"
            ),
            ConditionExpression="#status = :pending",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":pending": {"S": "pending"},
                ":delivered": {"S": "delivered"},
                ":delivered_at": {"S": delivered_at.isoformat()},
            },
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return
        raise


def _deliver(
    dynamodb,
    firehose,
    *,
    table_name: str,
    stream_name: str,
    key: dict[str, Any],
    item: dict[str, Any],
) -> None:
    if item.get("entity_type") != "usage-outbox" or item.get("status") != "pending":
        return
    firehose.put_record(
        DeliveryStreamName=stream_name,
        Record={"Data": _validate_payload(item)},
    )
    _acknowledge(dynamodb, table_name=table_name, key=key)


def _stream_records(
    event: dict[str, Any],
) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    result = []
    for record in event.get("Records") or ():
        if record.get("eventSource") != "aws:dynamodb":
            continue
        dynamodb = record.get("dynamodb") or {}
        image = dynamodb.get("NewImage")
        key = dynamodb.get("Keys")
        if not isinstance(image, dict) or not isinstance(key, dict):
            continue
        result.append((str(record.get("eventID") or ""), key, _deserialize(image)))
    return result


def _pending_record_pages(
    dynamodb,
    *,
    table_name: str,
    max_records: int,
) -> Iterator[list[tuple[str, dict[str, Any], dict[str, Any]]]]:
    """Yield bounded pages so an outage backlog cannot exhaust Lambda memory."""

    emitted = 0
    exclusive_start_key = None
    while emitted < max_records:
        page_limit = min(100, max_records - emitted)
        request = {
            "TableName": table_name,
            "IndexName": "usage-outbox-index",
            "KeyConditionExpression": "gsi2pk = :pending",
            "ExpressionAttributeValues": {":pending": {"S": "usage-outbox#pending"}},
            "Limit": page_limit,
            "ScanIndexForward": True,
        }
        if exclusive_start_key is not None:
            request["ExclusiveStartKey"] = exclusive_start_key
        response = dynamodb.query(**request)
        page = []
        for raw in response.get("Items") or ():
            item = _deserialize(raw)
            key = {"pk": raw["pk"], "sk": raw["sk"]}
            page.append((str(item.get("event_id") or ""), key, item))
        if page:
            emitted += len(page)
            yield page
        exclusive_start_key = response.get("LastEvaluatedKey")
        if not exclusive_start_key:
            return


def _scheduled_limit() -> int:
    raw = os.getenv("FINOPS_OUTBOX_SWEEP_MAX_RECORDS", "200")
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError("FINOPS_OUTBOX_SWEEP_MAX_RECORDS must be an integer") from error
    if not 1 <= value <= 1000:
        raise ValueError("FINOPS_OUTBOX_SWEEP_MAX_RECORDS must be between 1 and 1000")
    return value


def _has_time(context, *, reserve_ms: int = 5_000) -> bool:
    remaining = getattr(context, "get_remaining_time_in_millis", None)
    return remaining is None or remaining() > reserve_ms


def handler(event, context):
    """Deliver stream records or recover pending items on the scheduled sweep."""

    table_name = os.environ["FINOPS_BUDGET_TABLE"]
    stream_name = os.environ["FINOPS_USAGE_FIREHOSE"]
    dynamodb, firehose = _clients()
    is_stream = event.get("Records") is not None
    record_pages = (
        (_stream_records(event),)
        if is_stream
        else _pending_record_pages(
            dynamodb,
            table_name=table_name,
            max_records=_scheduled_limit(),
        )
    )
    failures = []
    scheduled_failure_count = 0
    truncated = False
    for records in record_pages:
        for record_id, key, item in records:
            if not is_stream and not _has_time(context):
                truncated = True
                break
            try:
                _deliver(
                    dynamodb,
                    firehose,
                    table_name=table_name,
                    stream_name=stream_name,
                    key=key,
                    item=item,
                )
            except Exception as error:  # Lambda retries the exact event or scheduled sweep.
                print(
                    json.dumps(
                        {
                            "event": "finops.usage_outbox.delivery_failed",
                            "event_id": str(item.get("event_id") or record_id),
                            "error_type": type(error).__name__,
                        },
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                )
                if is_stream:
                    failures.append({"itemIdentifier": record_id})
                else:
                    scheduled_failure_count += 1
        if truncated:
            break
    if truncated:
        print(
            json.dumps(
                {"event": "finops.usage_outbox.sweep_truncated"},
                separators=(",", ":"),
                sort_keys=True,
            )
        )
    if scheduled_failure_count:
        raise RuntimeError(
            f"{scheduled_failure_count} durable FinOps usage record(s) remain pending"
        )
    return {"batchItemFailures": failures}
