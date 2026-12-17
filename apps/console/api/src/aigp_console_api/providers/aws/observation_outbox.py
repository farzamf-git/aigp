"""Durable observation outbox for the shared Gateway (no observation is lost).

Settlement marks the correlation record ``settled`` and writes one outbox row in
the same DynamoDB transaction. The SQS message sent after the answer is only the
fast path: if it is lost, the row stays ``observation-pending`` and the scheduled
run of the observation sweeper projects it. Rows live in the client's own
correlation table on its existing ``pending-expiry`` index, under their own key
prefix, and have no physical TTL (F7.1).
"""

from __future__ import annotations

import hashlib

from agentic_harness.governance.finops.integrations.gateway import DynamoDBGatewayCorrelationStore
from agentic_harness.governance.finops.retention import PERSISTENT_STORAGE_RETENTION_VERSION

PENDING = "observation-pending"
KEY_PREFIX = "observation-outbox:"
GRACE_SECONDS = 300  # the SQS fast path normally projects first; the sweeper takes older rows
ENTITY_TYPE = "gateway-observation-outbox"


def outbox_key(request_id: str) -> str:
    return KEY_PREFIX + hashlib.sha256(request_id.encode()).hexdigest()


def outbox_row(client_id: str, request_id: str, now: int) -> dict:
    return {"request_id": outbox_key(request_id), "entity_type": ENTITY_TYPE, "schema_version": 1,
            "client_id": client_id, "native_request_id": request_id, "status": PENDING,
            "expires_at_epoch": now + GRACE_SECONDS,
            "storage_retention_version": PERSISTENT_STORAGE_RETENTION_VERSION}


def pending_request_ids(items, client_id: str) -> tuple[str, ...]:
    """Validate swept rows: a row of another kind or client fails closed."""
    found = []
    for item in items:
        if item.get("entity_type") != ENTITY_TYPE or item.get("client_id") != client_id \
                or not isinstance(item.get("native_request_id"), str) \
                or item.get("request_id") != outbox_key(item["native_request_id"]):
            raise ValueError("Observation outbox row differs from its client and key")
        found.append(item["native_request_id"])
    return tuple(found)


class DynamoDBObservationOutboxCorrelation(DynamoDBGatewayCorrelationStore):
    """The SDK correlation store plus the outbox row written in the settlement transaction."""

    def __init__(self, table_name: str, client_id: str, **kwargs) -> None:
        super().__init__(table_name, **kwargs)
        self.client_id = client_id

    def mark_settled_with_observation(self, request_id, *, outcome, lease_token, settlement_ref=None):
        now = int(self._clock())
        values = {":settling": "settling", ":settled": "settled", ":outcome": outcome, ":now": now,
                  ":lease_token": lease_token}
        update = "SET #status = :settled, outcome = :outcome, settled_at = :now, updated_at = :now"
        if settlement_ref is not None:
            update += ", settlement_ref = :settlement_ref"
            values[":settlement_ref"] = settlement_ref
        # Same update and condition as the SDK's mark_settled, plus the create-only outbox row.
        self._client.transact_write_items(TransactItems=[
            {"Update": {"TableName": self._table.name, "Key": {"request_id": request_id},
                        "UpdateExpression": update + " REMOVE lease_until, lease_token",
                        "ConditionExpression": "#status = :settling AND lease_token = :lease_token",
                        "ExpressionAttributeNames": {"#status": "status"},
                        "ExpressionAttributeValues": values}},
            {"Put": {"TableName": self._table.name, "Item": outbox_row(self.client_id, request_id, now),
                     "ConditionExpression": "attribute_not_exists(request_id)"}},
        ])
        record = self.get(request_id)
        if record is None or record.status != "settled":
            raise RuntimeError("DynamoDB did not return the settled correlation record")
        return record

    def pending_observations(self, *, limit: int = 100) -> tuple[str, ...]:
        response = self._table.query(
            IndexName="pending-expiry",
            KeyConditionExpression="#status = :pending AND expires_at_epoch <= :now",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":pending": PENDING, ":now": int(self._clock())},
            Limit=limit)
        return pending_request_ids(response.get("Items", ()), self.client_id)

    def observed(self, request_id: str) -> None:
        """Leave the pending index; an absent or already observed row is fine (idempotent)."""
        try:
            self._table.update_item(
                Key={"request_id": outbox_key(request_id)},
                UpdateExpression="SET #status = :observed REMOVE expires_at_epoch",
                ConditionExpression="#status = :pending",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={":observed": "observed", ":pending": PENDING})
        except self._client.exceptions.ConditionalCheckFailedException:
            pass
