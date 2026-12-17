"""Revision ledgers for curated long-term memory publication."""

from __future__ import annotations

import threading
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from agentic_harness.execution.memory.contracts.models import (
    MemoryRevision,
    PublicationStatus,
    utc_now,
)
from agentic_harness.execution.memory.errors import RevisionConflictError
from agentic_harness.shared.config import AwsEnvironment, as_region, client_kwargs


class NoOpRevisionLedger:
    """Disabled ledger; useful only with publication workflows disabled."""

    def get(self, logical_id: str, version: int) -> MemoryRevision | None:
        return None

    def put(self, revision: MemoryRevision) -> None:
        return None

    def transition(
        self,
        logical_id: str,
        version: int,
        *,
        expected: frozenset[PublicationStatus],
        status: PublicationStatus,
        provider_record_id: str | None = None,
        failure_reason: str | None = None,
    ) -> MemoryRevision:
        raise RevisionConflictError("no-op ledger cannot coordinate publication")


class InMemoryRevisionLedger:
    """Thread-safe conditional revision ledger for local use and tests."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: dict[tuple[str, int], MemoryRevision] = {}

    def get(self, logical_id: str, version: int) -> MemoryRevision | None:
        with self._lock:
            return self._items.get((logical_id, version))

    def put(self, revision: MemoryRevision) -> None:
        with self._lock:
            if revision.key in self._items:
                raise RevisionConflictError(f"memory revision already exists: {revision.key}")
            self._items[revision.key] = revision.model_copy(deep=True)

    def transition(
        self,
        logical_id: str,
        version: int,
        *,
        expected: frozenset[PublicationStatus],
        status: PublicationStatus,
        provider_record_id: str | None = None,
        failure_reason: str | None = None,
    ) -> MemoryRevision:
        key = (logical_id, version)
        with self._lock:
            current = self._items.get(key)
            if current is None or current.status not in expected:
                actual = current.status if current else None
                raise RevisionConflictError(
                    f"cannot transition revision {key} from {actual} to {status}"
                )
            updated = current.model_copy(
                update={
                    "status": status,
                    "provider_record_id": provider_record_id,
                    "failure_reason": failure_reason,
                    "updated_at": utc_now(),
                },
                deep=True,
            )
            self._items[key] = updated
            return updated


def _dynamodb_safe(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: _dynamodb_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_dynamodb_safe(item) for item in value]
    return value


def _revision_from_item(item: dict[str, Any]) -> MemoryRevision:
    """Parse a ledger item while ignoring DynamoDB's TTL projection field."""
    value = dict(item)
    value.pop("expires_at_epoch", None)
    return MemoryRevision.model_validate(value)


class DynamoDBRevisionLedger:
    """Conditional DynamoDB ledger with a lazily-created resource/table."""

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str | AwsEnvironment | None = None,
        table: Any | None = None,
        resource_factory: Callable[..., Any] | None = None,
    ) -> None:
        if not table_name:
            raise ValueError("table_name is required")
        self._table_name = table_name
        self._region_name = as_region(region_name) if region_name is not None else None
        self._resource_kwargs = client_kwargs(region_name) if region_name is not None else {}
        self._table_value = table
        self._resource_factory = resource_factory

    def _table(self) -> Any:
        if self._table_value is None:
            factory = self._resource_factory
            if factory is None:
                import boto3

                resource = boto3.resource("dynamodb", **self._resource_kwargs)
            else:
                resource = factory("dynamodb", region_name=self._region_name)
            self._table_value = resource.Table(self._table_name)
        return self._table_value

    def get(self, logical_id: str, version: int) -> MemoryRevision | None:
        response = self._table().get_item(
            Key={"logical_id": logical_id, "version": version},
            ConsistentRead=True,
        )
        item = response.get("Item")
        return _revision_from_item(item) if item else None

    def put(self, revision: MemoryRevision) -> None:
        item = _dynamodb_safe(revision.model_dump(mode="json", exclude_none=True))
        if revision.expires_at is not None:
            item["expires_at_epoch"] = int(revision.expires_at.timestamp())
        try:
            self._table().put_item(
                Item=item,
                ConditionExpression=(
                    "attribute_not_exists(logical_id) AND attribute_not_exists(version)"
                ),
            )
        except Exception as error:  # noqa: BLE001 - boto3 remains optional.
            if _error_code(error) == "ConditionalCheckFailedException":
                raise RevisionConflictError(
                    f"memory revision already exists: {revision.key}"
                ) from error
            raise

    def transition(
        self,
        logical_id: str,
        version: int,
        *,
        expected: frozenset[PublicationStatus],
        status: PublicationStatus,
        provider_record_id: str | None = None,
        failure_reason: str | None = None,
    ) -> MemoryRevision:
        if not expected:
            raise ValueError("at least one expected status is required")
        values: dict[str, Any] = {
            ":status": status.value,
            ":updated": utc_now().isoformat(),
        }
        update = "SET #status = :status, updated_at = :updated"
        if provider_record_id is not None:
            update += ", provider_record_id = :record"
            values[":record"] = provider_record_id
        if failure_reason is not None:
            update += ", failure_reason = :failure"
            values[":failure"] = failure_reason
        expected_tokens: list[str] = []
        for index, value in enumerate(sorted(expected)):
            token = f":expected{index}"
            expected_tokens.append(token)
            values[token] = value.value
        condition = f"#status IN ({', '.join(expected_tokens)})"
        try:
            response = self._table().update_item(
                Key={"logical_id": logical_id, "version": version},
                UpdateExpression=update,
                ConditionExpression=condition,
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues=values,
                ReturnValues="ALL_NEW",
            )
        except Exception as error:  # noqa: BLE001 - boto3 remains optional.
            if _error_code(error) == "ConditionalCheckFailedException":
                raise RevisionConflictError(
                    f"revision {(logical_id, version)} status changed concurrently"
                ) from error
            raise
        return _revision_from_item(response["Attributes"])


def _error_code(error: Exception) -> str | None:
    response = getattr(error, "response", None)
    if isinstance(response, dict):
        return response.get("Error", {}).get("Code")
    return None
