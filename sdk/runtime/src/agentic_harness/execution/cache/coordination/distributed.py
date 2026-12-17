"""Provider-neutral contracts for cross-runtime cache-fill coordination."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import Field, model_validator

from agentic_harness.execution.cache.contracts.models import CacheKey, ImmutableModel


class FillLeaseStatus(StrEnum):
    """Result of trying to own one distributed cache fill."""

    ACQUIRED = "acquired"
    CONTENDED = "contended"


class FillLease(ImmutableModel):
    """Opaque fenced lease returned by a distributed coordinator."""

    status: FillLeaseStatus
    key_digest: str = Field(pattern=r"^[0-9a-f]{12}$")
    owner_token: str | None = Field(
        default=None,
        min_length=16,
        max_length=256,
        pattern=r"^[a-zA-Z0-9_.:@/-]+$",
    )
    fence: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None

    @model_validator(mode="after")
    def _acquired_lease_is_complete(self) -> FillLease:
        supplied = (self.owner_token, self.fence, self.expires_at)
        complete = all(value is not None for value in supplied)
        if self.status is FillLeaseStatus.ACQUIRED and not complete:
            raise ValueError("acquired fill leases require owner, fence, and expiry")
        if self.status is FillLeaseStatus.CONTENDED and any(
            value is not None for value in supplied
        ):
            raise ValueError("contended fill leases must not expose ownership material")
        if self.expires_at is not None and self.expires_at.tzinfo is None:
            raise ValueError("fill lease expiry must be timezone-aware")
        return self


@runtime_checkable
class DistributedFillCoordinator(Protocol):
    """Lease/fencing boundary for DynamoDB, Valkey, or another coordinator.

    Implementations must compare owner token and fence on renew/release. Lease
    keys are opaque cache keys; raw prompts, identities, and arguments never
    cross this boundary.
    """

    @property
    def name(self) -> str: ...

    def acquire(self, key: CacheKey, *, lease_seconds: int) -> FillLease: ...

    def renew(self, lease: FillLease, *, lease_seconds: int) -> FillLease: ...

    def release(self, lease: FillLease) -> bool: ...
