"""Immutable, provider-neutral cache value objects."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class ImmutableModel(BaseModel):
    """Strict frozen base used by every public cache value object."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CacheClass(StrEnum):
    """A bounded classification used for policy and telemetry."""

    PROMPT = "prompt"
    MODEL_RESPONSE = "model-response"
    EXTRACTION = "extraction"
    TOOL = "tool"
    RETRIEVAL = "retrieval"
    EMBEDDING = "embedding"
    SEMANTIC = "semantic"
    METADATA = "metadata"


class CacheStatus(StrEnum):
    """Normalized result of one cache operation."""

    HIT = "hit"
    MISS = "miss"
    WRITE = "write"
    BYPASS = "bypass"
    REJECTED = "rejected"
    DELETED = "deleted"


_DIGEST_PATTERN = r"^[0-9a-f]{64}$"
_SAFE_NAME_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,127}$"


class CacheScope(ImmutableModel):
    """Opaque identity boundary for an entry.

    Every identity-bearing field is an HMAC digest. A scope with no identity
    digest must be explicitly marked shared.
    """

    namespace: str = Field(min_length=1, max_length=128, pattern=_SAFE_NAME_PATTERN)
    tenant_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    subject_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    agent_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    workload_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    job_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    authority_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    target_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    policy_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    contract_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    release_digest: str | None = Field(default=None, pattern=_DIGEST_PATTERN)
    shared: bool = False

    @model_validator(mode="after")
    def _private_by_default(self) -> CacheScope:
        digests = (
            self.tenant_digest,
            self.subject_digest,
            self.agent_digest,
            self.workload_digest,
            self.job_digest,
            self.authority_digest,
            self.target_digest,
            self.policy_digest,
            self.contract_digest,
            self.release_digest,
        )
        if self.shared and any(digests):
            raise ValueError("shared scopes must not carry identity digests")
        if not self.shared and not any(digests):
            raise ValueError("private scopes require at least one identity digest")
        return self

    @classmethod
    def private(cls, namespace: str, **digests: str | None) -> CacheScope:
        """Create an identity-scoped cache namespace."""
        return cls(namespace=namespace, shared=False, **digests)

    @classmethod
    def public(cls, namespace: str) -> CacheScope:
        """Create an explicitly shared namespace for non-sensitive data."""
        return cls(namespace=namespace, shared=True)

    def key_material(self) -> dict[str, Any]:
        """Return only opaque material suitable for the final key digest."""
        return self.model_dump(mode="json", exclude_none=True)


class CachePolicy(ImmutableModel):
    """Freshness, size, validation, and coalescing policy for one class."""

    cache_class: CacheClass
    ttl_seconds: int = Field(ge=1, le=31_536_000)
    enabled: bool = True
    max_entry_bytes: int = Field(default=350_000, ge=1, le=10_000_000)
    validate_hits: bool = True
    coalesce_misses: bool = True


class CacheKey(ImmutableModel):
    """Opaque backend key; it contains no caller key material."""

    cache_class: CacheClass
    namespace: str = Field(min_length=1, max_length=128, pattern=_SAFE_NAME_PATTERN)
    digest: str = Field(pattern=_DIGEST_PATTERN)
    key_version: str = Field(default="v1", min_length=1, max_length=32, pattern=_SAFE_NAME_PATTERN)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def storage_key(self) -> str:
        """Stable provider key with bounded, non-sensitive components."""
        return f"{self.key_version}:{self.cache_class.value}:{self.namespace}:{self.digest}"

    @property
    def diagnostic_digest(self) -> str:
        """Short digest safe for controlled diagnostic events."""
        return self.digest[:12]


class CacheEntry(ImmutableModel):
    """Serialized cache value and provider-neutral lifecycle metadata."""

    key: CacheKey
    payload: bytes
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    content_type: str = Field(default="application/json", min_length=1, max_length=128)
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _valid_lifetime_and_metadata(self) -> CacheEntry:
        if self.created_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("cache timestamps must be timezone-aware")
        if self.expires_at <= self.created_at:
            raise ValueError("expires_at must be after created_at")
        if len(self.metadata) > 20:
            raise ValueError("cache metadata is limited to 20 entries")
        for key, value in self.metadata.items():
            if not key or len(key) > 64 or len(value) > 256:
                raise ValueError("cache metadata keys/values exceed safe bounds")
        return self

    def is_expired(self, now: datetime) -> bool:
        """Return whether the entry is unavailable at ``now``."""
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        return now >= self.expires_at

    @property
    def size_bytes(self) -> int:
        """Approximate bounded-backend footprint."""
        metadata_bytes = sum(len(k.encode()) + len(v.encode()) for k, v in self.metadata.items())
        return len(self.payload) + metadata_bytes + len(self.key.storage_key.encode()) + 96


class CacheOutcome(ImmutableModel):
    """Content-free outcome safe to carry into logs and traces."""

    status: CacheStatus
    cache_class: CacheClass
    backend: str = Field(min_length=1, max_length=64, pattern=_SAFE_NAME_PATTERN)
    reason: str = Field(min_length=1, max_length=96, pattern=_SAFE_NAME_PATTERN)
    key_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")
    age_ms: float | None = Field(default=None, ge=0)
    latency_ms: float = Field(default=0, ge=0)
    coalesced: bool = False


class CacheEvidence(ImmutableModel):
    """Opaque journey and identity references safe for cache telemetry.

    These values are correlation evidence only. Backends and authorization
    implementations must not treat them as credentials or proof of access.
    """

    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    tenant_ref: str | None = Field(default=None, min_length=1, max_length=256)
    principal_ref: str | None = Field(default=None, min_length=1, max_length=256)
    agent_ref: str | None = Field(default=None, min_length=1, max_length=256)
    workload_ref: str | None = Field(default=None, min_length=1, max_length=512)
    authority_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_version: int | None = Field(default=None, ge=1)
    decision_ref: str | None = Field(default=None, min_length=1, max_length=256)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)

    def as_event_attributes(self) -> dict[str, str | int]:
        """Return a bounded flat projection containing no payload material."""

        return {
            key: value
            for key, value in self.model_dump(exclude_none=True).items()
            if isinstance(value, (str, int))
        }


class CacheEvent(ImmutableModel):
    """Injected observability event containing no payload or raw key material."""

    operation: str = Field(min_length=1, max_length=64, pattern=_SAFE_NAME_PATTERN)
    outcome: CacheOutcome
    evidence: CacheEvidence | None = None
