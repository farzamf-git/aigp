"""Deterministic in-process mutation leases with fencing tokens."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Lock

from agentic_harness_testing.contracts import Lease, LeaseRequest


class LeaseUnavailableError(RuntimeError):
    """Raised when an active owner already holds a resource lease."""


class StaleLeaseError(RuntimeError):
    """Raised when a heartbeat or release uses a stale fencing token."""


@dataclass(frozen=True, slots=True)
class _LeaseEntry:
    lease: Lease
    ttl_seconds: int


class InMemoryLeasePort:
    """Thread-safe local lease port suitable for single-process certification.

    Every acquisition after expiry receives a monotonically increasing fencing
    token, preventing stale owners from heartbeating or releasing a new lease.
    """

    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._entries: dict[str, _LeaseEntry] = {}
        self._fencing_tokens: dict[str, int] = {}
        self._lock = Lock()

    def acquire(self, request: LeaseRequest) -> Lease:
        with self._lock:
            now = self._aware_now()
            current = self._entries.get(request.resource_key)
            if current is not None and current.lease.expires_at > now:
                raise LeaseUnavailableError(f"resource lease is held by {current.lease.owner}")
            token = self._fencing_tokens.get(request.resource_key, 0) + 1
            lease = Lease(
                lease_id=request.lease_id,
                owner=request.owner,
                resource_key=request.resource_key,
                fencing_token=token,
                expires_at=now + timedelta(seconds=request.ttl_seconds),
            )
            self._entries[request.resource_key] = _LeaseEntry(
                lease=lease,
                ttl_seconds=request.ttl_seconds,
            )
            self._fencing_tokens[request.resource_key] = token
            return lease

    def heartbeat(self, lease: Lease) -> Lease:
        with self._lock:
            now = self._aware_now()
            entry = self._require_current(lease)
            if entry.lease.expires_at <= now:
                raise StaleLeaseError("cannot heartbeat an expired lease")
            renewed = lease.model_copy(
                update={"expires_at": now + timedelta(seconds=entry.ttl_seconds)}
            )
            self._entries[lease.resource_key] = _LeaseEntry(
                lease=renewed,
                ttl_seconds=entry.ttl_seconds,
            )
            return renewed

    def release(self, lease: Lease) -> None:
        with self._lock:
            self._require_current(lease)
            del self._entries[lease.resource_key]

    def _require_current(self, lease: Lease) -> _LeaseEntry:
        entry = self._entries.get(lease.resource_key)
        if entry is None or (
            entry.lease.lease_id,
            entry.lease.owner,
            entry.lease.fencing_token,
        ) != (lease.lease_id, lease.owner, lease.fencing_token):
            raise StaleLeaseError("lease is no longer current")
        return entry

    def _aware_now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("lease clock must return a timezone-aware datetime")
        return now
