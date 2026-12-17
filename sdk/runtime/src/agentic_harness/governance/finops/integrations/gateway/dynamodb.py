"""DynamoDB implementation of the Gateway correlation port."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentic_harness.governance.finops.retention import (
    PERSISTENT_STORAGE_RETENTION_VERSION,
    validate_persistent_storage_retention,
)


@dataclass(frozen=True, slots=True)
class DynamoDBCorrelationRecord:
    request_id: str
    document: dict[str, Any]
    status: str
    expires_at: int
    lease_until: int | None = None
    lease_token: str | None = None
    settled_at: int | None = None


@dataclass(frozen=True, slots=True)
class DynamoDBCorrelationClaim:
    acquired: bool
    record: DynamoDBCorrelationRecord | None
    reason: str
    lease_token: str | None = None


class DynamoDBGatewayCorrelationStore:
    """Persistent request identity with logical expiry and settlement leases."""

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str | None = None,
        resource=None,
        clock=None,
    ) -> None:
        if not table_name:
            raise ValueError("table_name is required")
        if resource is None:
            import boto3
            from botocore.config import Config

            resource = boto3.resource(
                "dynamodb",
                region_name=region_name,
                config=Config(
                    retries={"mode": "adaptive", "total_max_attempts": 5},
                    connect_timeout=3,
                    read_timeout=5,
                    user_agent_appid="aigp-gateway-finops/1.0",
                ),
            )
        self._table = resource.Table(table_name)
        self._client = self._table.meta.client
        self._clock = clock or (lambda: int(time.time()))

    @staticmethod
    def _record(item) -> DynamoDBCorrelationRecord | None:
        if not item:
            return None
        if "storage_retention_version" in item:
            validate_persistent_storage_retention(item)
        document = json.loads(str(item["document_json"]))
        if not isinstance(document, dict):
            raise ValueError("correlation document must be a JSON object")
        return DynamoDBCorrelationRecord(
            request_id=str(item["request_id"]),
            document=document,
            status=str(item.get("status") or "reserved"),
            expires_at=int(item["expires_at_epoch"]),
            lease_until=int(item["lease_until"]) if item.get("lease_until") is not None else None,
            lease_token=str(item["lease_token"]) if item.get("lease_token") else None,
            settled_at=int(item["settled_at"]) if item.get("settled_at") is not None else None,
        )

    def put_if_absent(
        self,
        request_id: str,
        document: Mapping[str, Any],
        *,
        ttl_seconds: int = 900,
    ) -> bool:
        if not request_id or ttl_seconds <= 0:
            raise ValueError("request_id and a positive ttl_seconds are required")
        now = int(self._clock())
        try:
            self._table.put_item(
                Item={
                    "request_id": request_id,
                    "entity_type": "gateway-finops-correlation",
                    "schema_version": 1,
                    "status": "reserved",
                    "document_json": json.dumps(
                        document,
                        separators=(",", ":"),
                        sort_keys=True,
                    ),
                    "created_at": now,
                    "updated_at": now,
                    "expires_at_epoch": now + ttl_seconds,
                    "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION,
                },
                ConditionExpression="attribute_not_exists(request_id)",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def get(
        self,
        request_id: str,
        *,
        consistent: bool = True,
    ) -> DynamoDBCorrelationRecord | None:
        response = self._table.get_item(
            Key={"request_id": request_id},
            ConsistentRead=consistent,
        )
        return self._record(response.get("Item"))

    def claim_settlement(
        self,
        request_id: str,
        *,
        lease_seconds: int = 30,
    ) -> DynamoDBCorrelationClaim:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = int(self._clock())
        lease_token = uuid.uuid4().hex
        try:
            response = self._table.update_item(
                Key={"request_id": request_id},
                UpdateExpression=(
                    "SET #status = :settling, lease_until = :lease_until, "
                    "lease_token = :lease_token, updated_at = :now"
                ),
                ConditionExpression=(
                    "attribute_exists(request_id) AND expires_at_epoch > :now AND "
                    "(#status = :reserved OR (#status = :settling AND lease_until < :now))"
                ),
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":reserved": "reserved",
                    ":settling": "settling",
                    ":now": now,
                    ":lease_until": now + lease_seconds,
                    ":lease_token": lease_token,
                },
                ReturnValues="ALL_NEW",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            record = self.get(request_id)
            if record is None:
                return DynamoDBCorrelationClaim(False, None, "missing")
            if record.expires_at <= now:
                return DynamoDBCorrelationClaim(False, record, "expired")
            if record.status == "settled":
                return DynamoDBCorrelationClaim(False, record, "already-settled")
            return DynamoDBCorrelationClaim(False, record, "lease-held")
        return DynamoDBCorrelationClaim(
            True,
            self._record(response.get("Attributes")),
            "acquired",
            lease_token,
        )

    def claim_reconciliation(
        self,
        request_id: str,
        *,
        lease_seconds: int = 30,
    ) -> DynamoDBCorrelationClaim:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = int(self._clock())
        lease_token = uuid.uuid4().hex
        try:
            response = self._table.update_item(
                Key={"request_id": request_id},
                UpdateExpression=(
                    "SET #status = :settling, lease_until = :lease_until, "
                    "lease_token = :lease_token, updated_at = :now"
                ),
                ConditionExpression=(
                    "attribute_exists(request_id) AND expires_at_epoch <= :now AND "
                    "(#status = :reserved OR (#status = :settling AND lease_until < :now))"
                ),
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":reserved": "reserved",
                    ":settling": "settling",
                    ":now": now,
                    ":lease_until": now + lease_seconds,
                    ":lease_token": lease_token,
                },
                ReturnValues="ALL_NEW",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            record = self.get(request_id)
            if record is None:
                return DynamoDBCorrelationClaim(False, None, "missing")
            if record.status == "settled":
                return DynamoDBCorrelationClaim(False, record, "already-settled")
            if record.expires_at > now:
                return DynamoDBCorrelationClaim(False, record, "not-expired")
            return DynamoDBCorrelationClaim(False, record, "lease-held")
        return DynamoDBCorrelationClaim(
            True,
            self._record(response.get("Attributes")),
            "acquired",
            lease_token,
        )

    def mark_settled(
        self,
        request_id: str,
        *,
        outcome: str,
        lease_token: str,
        settlement_ref: str | None = None,
    ) -> DynamoDBCorrelationRecord:
        now = int(self._clock())
        values = {
            ":settling": "settling",
            ":settled": "settled",
            ":outcome": outcome,
            ":now": now,
            ":lease_token": lease_token,
        }
        update = (
            "SET #status = :settled, outcome = :outcome, settled_at = :now, "
            "updated_at = :now REMOVE lease_until, lease_token"
        )
        if settlement_ref is not None:
            update = (
                "SET #status = :settled, outcome = :outcome, settled_at = :now, "
                "updated_at = :now, settlement_ref = :settlement_ref "
                "REMOVE lease_until, lease_token"
            )
            values[":settlement_ref"] = settlement_ref
        try:
            response = self._table.update_item(
                Key={"request_id": request_id},
                UpdateExpression=update,
                ConditionExpression="#status = :settling AND lease_token = :lease_token",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            # T7: a retried write whose first response was lost finds its own settlement.
            item = self._table.get_item(
                Key={"request_id": request_id}, ConsistentRead=True
            ).get("Item")
            if (
                item
                and item.get("status") == "settled"
                and item.get("outcome") == outcome
                and item.get("settlement_ref") == settlement_ref
            ):
                return self._record(item)
            raise
        record = self._record(response.get("Attributes"))
        if record is None:
            raise RuntimeError("DynamoDB did not return the settled correlation record")
        return record

    def release_claim(self, request_id: str, *, lease_token: str) -> bool:
        try:
            self._table.update_item(
                Key={"request_id": request_id},
                UpdateExpression=(
                    "SET #status = :reserved, updated_at = :now "
                    "REMOVE lease_until, lease_token"
                ),
                ConditionExpression="#status = :settling AND lease_token = :lease_token",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":reserved": "reserved",
                    ":settling": "settling",
                    ":now": int(self._clock()),
                    ":lease_token": lease_token,
                },
            )
        except self._client.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def expired_unsettled(self, *, limit: int = 100) -> tuple[DynamoDBCorrelationRecord, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        now = int(self._clock())
        records: list[DynamoDBCorrelationRecord] = []
        for status in ("reserved", "settling"):
            response = self._table.query(
                IndexName="pending-expiry",
                KeyConditionExpression="#status = :status AND expires_at_epoch <= :now",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":status": status, ":now": now},
                Limit=limit - len(records),
            )
            records.extend(
                record
                for item in response.get("Items", ())
                if (record := self._record(item)) is not None
                and (record.lease_until is None or record.lease_until < now)
            )
            if len(records) >= limit:
                break
        return tuple(records)

    def due_for_reconciliation(
        self,
        *,
        limit: int = 100,
    ) -> tuple[DynamoDBCorrelationRecord, ...]:
        """Compatibility alias for consumers naming the sweeper operation."""

        return self.expired_unsettled(limit=limit)
