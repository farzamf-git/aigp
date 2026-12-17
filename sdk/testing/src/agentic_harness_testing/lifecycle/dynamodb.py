"""DynamoDB-backed remote mutation leases with monotonic fencing tokens."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from botocore.exceptions import (
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from agentic_harness_testing.contracts import Lease, LeaseRequest
from agentic_harness_testing.lifecycle.leases import LeaseUnavailableError, StaleLeaseError

_TRANSIENT_SERVICE_CODES = frozenset(
    {
        "InternalServerError",
        "ProvisionedThroughputExceededException",
        "ReplicatedWriteConflictException",
        "RequestLimitExceeded",
        "ServiceUnavailable",
        "ThrottlingException",
    }
)
_TRANSIENT_TRANSPORT_ERRORS = (
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)


class DynamoDbClient(Protocol):
    """Minimal low-level DynamoDB client surface required by the lease port."""

    def update_item(self, **kwargs: Any) -> Mapping[str, Any]: ...


class DynamoDbLeasePort:
    """Remote lease port using one DynamoDB item per protected resource.

    The item is retained after release so its fencing token can only increase.
    Acquisition, renewal, and release are conditional writes, preventing a
    stale process from extending or clearing a lease acquired by another owner.
    """

    def __init__(
        self,
        *,
        client: DynamoDbClient,
        table_name: str,
        clock: Callable[[], datetime] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        retry_delay_seconds: float = 0.1,
    ) -> None:
        if not table_name.strip():
            raise ValueError("table_name must not be empty")
        if not 0 <= retry_delay_seconds <= 5:
            raise ValueError("retry_delay_seconds must be between zero and five")
        self._client = client
        self._table_name = table_name
        self._clock = clock or (lambda: datetime.now(UTC))
        self._sleeper = sleeper
        self._retry_delay_seconds = retry_delay_seconds

    def acquire(self, request: LeaseRequest) -> Lease:
        _, now_epoch = self._now()
        expires_epoch = now_epoch + request.ttl_seconds
        try:
            response = self._update_item(
                TableName=self._table_name,
                Key={"resource_key": {"S": request.resource_key}},
                UpdateExpression=(
                    "SET #lease_id = :lease_id, #owner = :owner, #ttl = :ttl, "
                    "#expires = :expires, #updated = :now ADD #token :one"
                ),
                ConditionExpression=("attribute_not_exists(#owner) OR #expires <= :now"),
                ExpressionAttributeNames={
                    "#lease_id": "lease_id",
                    "#owner": "owner",
                    "#ttl": "ttl_seconds",
                    "#expires": "expires_at_epoch",
                    "#updated": "updated_at_epoch",
                    "#token": "fencing_token",
                },
                ExpressionAttributeValues={
                    ":lease_id": {"S": request.lease_id},
                    ":owner": {"S": request.owner},
                    ":ttl": {"N": str(request.ttl_seconds)},
                    ":expires": {"N": str(expires_epoch)},
                    ":now": {"N": str(now_epoch)},
                    ":one": {"N": "1"},
                },
                ReturnValues="ALL_NEW",
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except Exception as error:  # noqa: BLE001 - the client is injected.
            if _error_code(error) == "ConditionalCheckFailedException":
                failed = _failed_item(error)
                if _same_active_lease(failed, request=request, now_epoch=self._now()[1]):
                    return _lease_from_item(failed)
                holder = failed.get("owner", {}).get("S")
                suffix = f" by {holder}" if holder else ""
                raise LeaseUnavailableError(f"resource lease is already held{suffix}") from error
            raise
        return _lease_from_attributes(response)

    def heartbeat(self, lease: Lease) -> Lease:
        _, now_epoch = self._now()
        try:
            response = self._update_item(
                TableName=self._table_name,
                Key={"resource_key": {"S": lease.resource_key}},
                UpdateExpression=("SET #expires = :now + #ttl, #updated = :now"),
                ConditionExpression=(
                    "#lease_id = :lease_id AND #owner = :owner "
                    "AND #token = :token AND #expires > :now"
                ),
                ExpressionAttributeNames={
                    "#lease_id": "lease_id",
                    "#owner": "owner",
                    "#ttl": "ttl_seconds",
                    "#expires": "expires_at_epoch",
                    "#updated": "updated_at_epoch",
                    "#token": "fencing_token",
                },
                ExpressionAttributeValues={
                    ":lease_id": {"S": lease.lease_id},
                    ":owner": {"S": lease.owner},
                    ":token": {"N": str(lease.fencing_token)},
                    ":now": {"N": str(now_epoch)},
                },
                ReturnValues="ALL_NEW",
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except Exception as error:  # noqa: BLE001 - the client is injected.
            if _error_code(error) == "ConditionalCheckFailedException":
                raise StaleLeaseError(
                    "lease was lost, replaced, or expired before heartbeat"
                ) from error
            raise
        return _lease_from_attributes(response)

    def release(self, lease: Lease) -> None:
        _, now_epoch = self._now()
        try:
            self._update_item(
                TableName=self._table_name,
                Key={"resource_key": {"S": lease.resource_key}},
                UpdateExpression=(
                    "SET #expires = :now, #updated = :now REMOVE #lease_id, #owner, #ttl"
                ),
                ConditionExpression=(
                    "#lease_id = :lease_id AND #owner = :owner AND #token = :token"
                ),
                ExpressionAttributeNames={
                    "#lease_id": "lease_id",
                    "#owner": "owner",
                    "#ttl": "ttl_seconds",
                    "#expires": "expires_at_epoch",
                    "#updated": "updated_at_epoch",
                    "#token": "fencing_token",
                },
                ExpressionAttributeValues={
                    ":lease_id": {"S": lease.lease_id},
                    ":owner": {"S": lease.owner},
                    ":token": {"N": str(lease.fencing_token)},
                    ":now": {"N": str(now_epoch)},
                },
                ReturnValues="NONE",
                ReturnValuesOnConditionCheckFailure="ALL_OLD",
            )
        except Exception as error:  # noqa: BLE001 - the client is injected.
            if _error_code(error) == "ConditionalCheckFailedException":
                if _same_released_tombstone(_failed_item(error), lease=lease):
                    return
                raise StaleLeaseError("lease was lost or replaced before release") from error
            raise

    def _update_item(self, **kwargs: Any) -> Mapping[str, Any]:
        """Execute one conditional write with at most one transient retry."""

        for attempt in range(2):
            try:
                return self._client.update_item(**kwargs)
            except Exception as error:  # noqa: BLE001 - the client is injected.
                if attempt == 0 and _is_transient(error):
                    self._sleeper(self._retry_delay_seconds)
                    continue
                raise
        raise AssertionError("DynamoDB retry loop exhausted without returning or raising")

    def _now(self) -> tuple[datetime, int]:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("lease clock must return a timezone-aware datetime")
        utc_now = now.astimezone(UTC)
        return utc_now, int(utc_now.timestamp())


def _lease_from_attributes(response: Mapping[str, Any]) -> Lease:
    attributes = response.get("Attributes")
    if not isinstance(attributes, Mapping):
        raise RuntimeError("DynamoDB lease update returned no attributes")
    return _lease_from_item(attributes)


def _lease_from_item(attributes: Mapping[str, Any]) -> Lease:
    """Decode one complete active lease item."""

    try:
        expires_epoch = int(attributes["expires_at_epoch"]["N"])
        return Lease(
            lease_id=attributes["lease_id"]["S"],
            owner=attributes["owner"]["S"],
            resource_key=attributes["resource_key"]["S"],
            fencing_token=int(attributes["fencing_token"]["N"]),
            expires_at=datetime.fromtimestamp(expires_epoch, tz=UTC),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("DynamoDB lease item has an invalid shape") from error


def _error_code(error: Exception) -> str | None:
    response = getattr(error, "response", None)
    if not isinstance(response, Mapping):
        return None
    details = response.get("Error")
    if not isinstance(details, Mapping):
        return None
    code = details.get("Code")
    return code if isinstance(code, str) else None


def _failed_item(error: Exception) -> Mapping[str, Any]:
    response = getattr(error, "response", None)
    if not isinstance(response, Mapping):
        return {}
    item = response.get("Item")
    return item if isinstance(item, Mapping) else {}


def _same_active_lease(
    item: Mapping[str, Any],
    *,
    request: LeaseRequest,
    now_epoch: int,
) -> bool:
    """Recognize an acquire that succeeded before its response was lost."""

    try:
        return (
            item["lease_id"]["S"] == request.lease_id
            and item["owner"]["S"] == request.owner
            and item["resource_key"]["S"] == request.resource_key
            and int(item["expires_at_epoch"]["N"]) > now_epoch
            and int(item["fencing_token"]["N"]) >= 1
        )
    except (KeyError, TypeError, ValueError):
        return False


def _same_released_tombstone(item: Mapping[str, Any], *, lease: Lease) -> bool:
    """Recognize a release that succeeded before its response was lost."""

    try:
        return (
            "lease_id" not in item
            and "owner" not in item
            and item["resource_key"]["S"] == lease.resource_key
            and int(item["fencing_token"]["N"]) == lease.fencing_token
        )
    except (KeyError, TypeError, ValueError):
        return False


def _is_transient(error: Exception) -> bool:
    """Return whether one DynamoDB failure is safe for the single retry."""

    if isinstance(error, _TRANSIENT_TRANSPORT_ERRORS):
        return True
    code = _error_code(error)
    return code in _TRANSIENT_SERVICE_CODES
