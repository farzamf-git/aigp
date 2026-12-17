"""Tests for local fenced lease behavior."""

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness_testing.contracts import LeaseRequest
from agentic_harness_testing.lifecycle import (
    InMemoryLeasePort,
    LeaseUnavailableError,
    StaleLeaseError,
)


def test_lease_blocks_concurrent_owner_and_fences_expired_owner() -> None:
    now = datetime(2026, 9, 23, tzinfo=UTC)
    clock_value = [now]
    port = InMemoryLeasePort(clock=lambda: clock_value[0])
    first = port.acquire(
        LeaseRequest(
            lease_id="lease-1",
            owner="owner-1",
            resource_key="deployment",
            ttl_seconds=30,
        )
    )

    with pytest.raises(LeaseUnavailableError, match="owner-1"):
        port.acquire(
            LeaseRequest(
                lease_id="lease-2",
                owner="owner-2",
                resource_key="deployment",
                ttl_seconds=30,
            )
        )

    clock_value[0] = now + timedelta(seconds=31)
    second = port.acquire(
        LeaseRequest(
            lease_id="lease-2",
            owner="owner-2",
            resource_key="deployment",
            ttl_seconds=30,
        )
    )

    assert second.fencing_token == first.fencing_token + 1
    with pytest.raises(StaleLeaseError):
        port.release(first)


def test_heartbeat_renews_current_lease() -> None:
    now = datetime(2026, 9, 23, tzinfo=UTC)
    clock_value = [now]
    port = InMemoryLeasePort(clock=lambda: clock_value[0])
    lease = port.acquire(
        LeaseRequest(
            lease_id="lease-1",
            owner="owner",
            resource_key="deployment",
            ttl_seconds=30,
        )
    )
    clock_value[0] = now + timedelta(seconds=10)

    renewed = port.heartbeat(lease)

    assert renewed.expires_at == now + timedelta(seconds=40)
    port.release(renewed)
