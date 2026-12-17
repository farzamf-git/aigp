"""In-memory Gateway correlation adapter for local harnesses and tests."""

from __future__ import annotations

import copy
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class InMemoryCorrelationRecord:
    request_id: str
    document: dict[str, Any]
    status: str
    expires_at: int
    lease_until: int | None = None
    lease_token: str | None = None
    outcome: str | None = None
    settlement_ref: str | None = None


@dataclass(frozen=True, slots=True)
class InMemoryCorrelationClaim:
    acquired: bool
    record: InMemoryCorrelationRecord | None
    reason: str
    lease_token: str | None = None


class InMemoryGatewayCorrelationStore:
    """Process-local correlation port with independently owned read snapshots."""

    def __init__(self, *, clock=None) -> None:
        self._clock = clock or (lambda: int(time.time()))
        self._records: dict[str, InMemoryCorrelationRecord] = {}

    def put_if_absent(
        self,
        request_id: str,
        document: Mapping[str, Any],
        *,
        ttl_seconds: int,
    ) -> bool:
        if not request_id or ttl_seconds <= 0:
            raise ValueError("request_id and a positive ttl_seconds are required")
        if request_id in self._records:
            return False
        self._records[request_id] = InMemoryCorrelationRecord(
            request_id=request_id,
            document=copy.deepcopy(dict(document)),
            status="reserved",
            expires_at=int(self._clock()) + ttl_seconds,
        )
        return True

    def get(self, request_id: str) -> InMemoryCorrelationRecord | None:
        return copy.deepcopy(self._records.get(request_id))

    def claim_settlement(
        self,
        request_id: str,
        *,
        lease_seconds: int,
    ) -> InMemoryCorrelationClaim:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = int(self._clock())
        record = self.get(request_id)
        if record is None:
            return InMemoryCorrelationClaim(False, None, "missing")
        if record.expires_at <= now:
            return InMemoryCorrelationClaim(False, record, "expired")
        if record.status == "settled":
            return InMemoryCorrelationClaim(False, record, "already-settled")
        if record.status == "settling" and (record.lease_until or 0) >= now:
            return InMemoryCorrelationClaim(False, record, "lease-held")
        lease_token = uuid.uuid4().hex
        claimed = InMemoryCorrelationRecord(
            request_id=record.request_id,
            document=record.document,
            status="settling",
            expires_at=record.expires_at,
            lease_until=now + lease_seconds,
            lease_token=lease_token,
        )
        self._records[request_id] = claimed
        return InMemoryCorrelationClaim(True, copy.deepcopy(claimed), "acquired", lease_token)

    def claim_reconciliation(
        self,
        request_id: str,
        *,
        lease_seconds: int = 30,
    ) -> InMemoryCorrelationClaim:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        now = int(self._clock())
        record = self.get(request_id)
        if record is None:
            return InMemoryCorrelationClaim(False, None, "missing")
        if record.status == "settled":
            return InMemoryCorrelationClaim(False, record, "already-settled")
        if record.expires_at > now:
            return InMemoryCorrelationClaim(False, record, "not-expired")
        if record.status == "settling" and (record.lease_until or 0) >= now:
            return InMemoryCorrelationClaim(False, record, "lease-held")
        lease_token = uuid.uuid4().hex
        claimed = InMemoryCorrelationRecord(
            request_id=record.request_id,
            document=record.document,
            status="settling",
            expires_at=record.expires_at,
            lease_until=now + lease_seconds,
            lease_token=lease_token,
        )
        self._records[request_id] = claimed
        return InMemoryCorrelationClaim(True, copy.deepcopy(claimed), "acquired", lease_token)

    def mark_settled(
        self,
        request_id: str,
        *,
        outcome: str,
        lease_token: str,
        settlement_ref: str | None = None,
    ) -> InMemoryCorrelationRecord:
        record = self._records[request_id]
        if (
            record.status == "settled"
            and record.outcome == outcome
            and record.settlement_ref == settlement_ref
        ):
            return copy.deepcopy(record)  # idempotent repeat of the same settlement (T7)
        if record.status != "settling" or record.lease_token != lease_token:
            raise ValueError("Gateway correlation settlement lease is not owned")
        settled = InMemoryCorrelationRecord(
            request_id=record.request_id,
            document=record.document,
            status="settled",
            expires_at=record.expires_at,
            outcome=outcome,
            settlement_ref=settlement_ref,
        )
        self._records[request_id] = settled
        return copy.deepcopy(settled)

    def release_claim(self, request_id: str, *, lease_token: str) -> bool:
        record = self._records.get(request_id)
        if (
            record is None
            or record.status != "settling"
            or record.lease_token != lease_token
        ):
            return False
        self._records[request_id] = InMemoryCorrelationRecord(
            request_id=record.request_id,
            document=record.document,
            status="reserved",
            expires_at=record.expires_at,
        )
        return True

    def expired_unsettled(self, *, limit: int = 100) -> tuple[InMemoryCorrelationRecord, ...]:
        """Return records requiring conservative background reconciliation."""

        if limit <= 0:
            raise ValueError("limit must be positive")
        now = int(self._clock())
        return tuple(
            copy.deepcopy(record)
            for record in self._records.values()
            if record.status != "settled" and record.expires_at <= now
        )[:limit]
