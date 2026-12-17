"""Tests for the injected-client DynamoDB remote lease adapter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from botocore.exceptions import EndpointConnectionError

from agentic_harness_testing.contracts import LeaseRequest
from agentic_harness_testing.lifecycle.dynamodb import DynamoDbLeasePort
from agentic_harness_testing.lifecycle.leases import (
    LeaseUnavailableError,
    StaleLeaseError,
)

NOW = datetime(2026, 9, 23, 8, 30, tzinfo=UTC)


class ConditionalCheckFailed(Exception):
    def __init__(self, item: dict[str, Any] | None = None) -> None:
        super().__init__("conditional check failed")
        self.response = {
            "Error": {"Code": "ConditionalCheckFailedException"},
            **({"Item": item} if item else {}),
        }


class ServiceError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeDynamoDbClient:
    """Small deterministic interpreter for the adapter's conditional writes."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, dict[str, str]]] = {}
        self.calls: list[dict[str, Any]] = []
        self.failures: list[Exception] = []

    def update_item(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        if self.failures:
            raise self.failures.pop(0)
        key = kwargs["Key"]["resource_key"]["S"]
        current = self.items.get(key)
        values = kwargs["ExpressionAttributeValues"]
        update = kwargs["UpdateExpression"]

        if "ADD #token :one" in update:
            now = int(values[":now"]["N"])
            if current and "owner" in current and int(current["expires_at_epoch"]["N"]) > now:
                raise ConditionalCheckFailed(dict(current))
            token = int(current["fencing_token"]["N"]) + 1 if current else 1
            item = {
                "resource_key": {"S": key},
                "lease_id": values[":lease_id"],
                "owner": values[":owner"],
                "ttl_seconds": values[":ttl"],
                "expires_at_epoch": values[":expires"],
                "updated_at_epoch": values[":now"],
                "fencing_token": {"N": str(token)},
            }
            self.items[key] = item
            return {"Attributes": dict(item)}

        if "#expires = :now + #ttl" in update:
            self._require_current(current, values, require_unexpired=True)
            assert current is not None
            now = int(values[":now"]["N"])
            ttl = int(current["ttl_seconds"]["N"])
            current["expires_at_epoch"] = {"N": str(now + ttl)}
            current["updated_at_epoch"] = values[":now"]
            return {"Attributes": dict(current)}

        self._require_current(current, values, require_unexpired=False)
        assert current is not None
        current["expires_at_epoch"] = values[":now"]
        current["updated_at_epoch"] = values[":now"]
        current.pop("lease_id")
        current.pop("owner")
        current.pop("ttl_seconds")
        return {}

    @staticmethod
    def _require_current(
        current: dict[str, dict[str, str]] | None,
        values: dict[str, dict[str, str]],
        *,
        require_unexpired: bool,
    ) -> None:
        expected = (
            values[":lease_id"]["S"],
            values[":owner"]["S"],
            values[":token"]["N"],
        )
        actual = (
            current.get("lease_id", {}).get("S") if current else None,
            current.get("owner", {}).get("S") if current else None,
            current.get("fencing_token", {}).get("N") if current else None,
        )
        now = int(values[":now"]["N"])
        expired = (
            require_unexpired
            and current is not None
            and int(current["expires_at_epoch"]["N"]) <= now
        )
        if actual != expected or expired:
            raise ConditionalCheckFailed(dict(current) if current else None)


def _request(lease_id: str, owner: str) -> LeaseRequest:
    return LeaseRequest(
        lease_id=lease_id,
        owner=owner,
        resource_key="live-certification",
        ttl_seconds=30,
    )


def test_acquire_is_conditional_and_reports_current_holder() -> None:
    client = FakeDynamoDbClient()
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: NOW,
    )

    lease = port.acquire(_request("lease-1", "runner-1"))

    assert lease.fencing_token == 1
    assert lease.expires_at == NOW + timedelta(seconds=30)
    call = client.calls[-1]
    assert call["ConditionExpression"] == ("attribute_not_exists(#owner) OR #expires <= :now")
    assert call["ReturnValuesOnConditionCheckFailure"] == "ALL_OLD"
    with pytest.raises(LeaseUnavailableError, match="runner-1"):
        port.acquire(_request("lease-2", "runner-2"))


def test_expiry_and_release_preserve_monotonic_fencing_tokens() -> None:
    client = FakeDynamoDbClient()
    clock = [NOW]
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: clock[0],
    )
    first = port.acquire(_request("lease-1", "runner-1"))

    clock[0] = NOW + timedelta(seconds=31)
    second = port.acquire(_request("lease-2", "runner-2"))
    assert second.fencing_token == 2
    with pytest.raises(StaleLeaseError, match="release"):
        port.release(first)

    port.release(second)
    third = port.acquire(_request("lease-3", "runner-3"))
    assert third.fencing_token == 3


def test_heartbeat_renews_only_the_current_unexpired_holder_and_token() -> None:
    client = FakeDynamoDbClient()
    clock = [NOW]
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: clock[0],
    )
    lease = port.acquire(_request("lease-1", "runner-1"))
    clock[0] = NOW + timedelta(seconds=10)

    renewed = port.heartbeat(lease)

    assert renewed.expires_at == NOW + timedelta(seconds=40)
    assert "#token = :token" in client.calls[-1]["ConditionExpression"]
    clock[0] = NOW + timedelta(seconds=41)
    with pytest.raises(StaleLeaseError, match="expired"):
        port.heartbeat(renewed)


def test_release_requires_current_holder_and_token() -> None:
    client = FakeDynamoDbClient()
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: NOW,
    )
    lease = port.acquire(_request("lease-1", "runner-1"))
    stale = lease.model_copy(update={"fencing_token": lease.fencing_token + 1})

    with pytest.raises(StaleLeaseError, match="release"):
        port.release(stale)

    assert client.items["live-certification"]["owner"]["S"] == "runner-1"
    port.release(lease)
    item = client.items["live-certification"]
    assert "owner" not in item
    assert item["fencing_token"]["N"] == "1"


def test_clock_must_be_timezone_aware_and_is_normalized_to_utc_epoch() -> None:
    client = FakeDynamoDbClient()
    naive_port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: datetime(2026, 9, 23, 8, 30),
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        naive_port.acquire(_request("lease-1", "runner-1"))

    offset_now = datetime.fromisoformat("2026-09-23T16:30:00+08:00")
    utc_port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: offset_now,
    )
    lease = utc_port.acquire(_request("lease-2", "runner-2"))
    assert lease.expires_at == NOW + timedelta(seconds=30)


@pytest.mark.parametrize(
    "failure",
    [
        ServiceError("InternalServerError"),
        EndpointConnectionError(endpoint_url="https://dynamodb.us-west-2.amazonaws.com"),
    ],
    ids=("service", "transport"),
)
@pytest.mark.parametrize("operation", ["acquire", "heartbeat", "release"])
def test_each_lease_operation_retries_one_transient_failure(operation, failure) -> None:
    client = FakeDynamoDbClient()
    sleeps: list[float] = []
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: NOW,
        sleeper=sleeps.append,
        retry_delay_seconds=0.25,
    )
    lease = None
    if operation != "acquire":
        lease = port.acquire(_request("lease-1", "runner-1"))
        client.calls.clear()
    client.failures.append(failure)

    if operation == "acquire":
        lease = port.acquire(_request("lease-1", "runner-1"))
    elif operation == "heartbeat":
        assert lease is not None
        lease = port.heartbeat(lease)
    else:
        assert lease is not None
        port.release(lease)

    assert len(client.calls) == 2
    assert sleeps == [0.25]


def test_transient_retry_is_bounded_to_one_additional_attempt() -> None:
    client = FakeDynamoDbClient()
    sleeps: list[float] = []
    client.failures.extend(
        [
            ServiceError("InternalServerError"),
            ServiceError("InternalServerError"),
        ]
    )
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: NOW,
        sleeper=sleeps.append,
        retry_delay_seconds=0.25,
    )

    with pytest.raises(ServiceError, match="InternalServerError"):
        port.acquire(_request("lease-1", "runner-1"))

    assert len(client.calls) == 2
    assert sleeps == [0.25]


@pytest.mark.parametrize("operation", ["acquire", "release"])
def test_ambiguous_success_retry_recovers_from_matching_conditional_image(operation) -> None:
    class AppliedThenDisconnectedClient(FakeDynamoDbClient):
        fail_after_update = False

        def update_item(self, **kwargs):
            result = super().update_item(**kwargs)
            if self.fail_after_update:
                self.fail_after_update = False
                raise EndpointConnectionError(
                    endpoint_url="https://dynamodb.us-west-2.amazonaws.com"
                )
            return result

    client = AppliedThenDisconnectedClient()
    sleeps: list[float] = []
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: NOW,
        sleeper=sleeps.append,
        retry_delay_seconds=0.25,
    )
    lease = None
    if operation == "release":
        lease = port.acquire(_request("lease-1", "runner-1"))
        client.calls.clear()
    client.fail_after_update = True

    if operation == "acquire":
        lease = port.acquire(_request("lease-1", "runner-1"))
        assert lease.fencing_token == 1
        assert client.items["live-certification"]["fencing_token"]["N"] == "1"
    else:
        assert lease is not None
        port.release(lease)
        assert "owner" not in client.items["live-certification"]

    assert len(client.calls) == 2
    assert sleeps == [0.25]


@pytest.mark.parametrize(
    "failure",
    [
        ConditionalCheckFailed(),
        ServiceError("AccessDeniedException"),
        ServiceError("ValidationException"),
    ],
    ids=("ownership", "authorization", "configuration"),
)
def test_non_transient_lease_failures_are_never_retried(failure) -> None:
    client = FakeDynamoDbClient()
    sleeps: list[float] = []
    client.failures.append(failure)
    port = DynamoDbLeasePort(
        client=client,
        table_name="certification-leases",
        clock=lambda: NOW,
        sleeper=sleeps.append,
        retry_delay_seconds=0.25,
    )

    expected = LeaseUnavailableError if isinstance(failure, ConditionalCheckFailed) else ServiceError
    with pytest.raises(expected):
        port.acquire(_request("lease-1", "runner-1"))

    assert len(client.calls) == 1
    assert sleeps == []
