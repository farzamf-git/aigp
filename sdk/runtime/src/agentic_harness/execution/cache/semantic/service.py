"""Persistent semantic-cache orchestration and provider-neutral contracts."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from time import perf_counter
from typing import Any, Protocol, runtime_checkable

from pydantic import Field, model_validator

from agentic_harness.execution.cache.contracts.models import (
    CacheEntry,
    CacheEvent,
    CacheEvidence,
    CacheKey,
    CacheOutcome,
    CacheStatus,
    ImmutableModel,
    utc_now,
)
from agentic_harness.execution.cache.contracts.protocols import (
    CacheAuthorizer,
    CacheCodec,
    CacheEventHook,
    CacheEvidenceProvider,
    CacheValidationHook,
    accept_value,
    no_evidence,
    noop_event,
)
from agentic_harness.execution.cache.exact.codecs import JsonCacheCodec
from agentic_harness.execution.cache.integrations.context import CacheIntegration


class SemanticCacheMode(StrEnum):
    """Whether semantic matches are disabled, observed, or served."""

    OFF = "off"
    SHADOW = "shadow"
    SERVE = "serve"


class SemanticQuery(ImmutableModel):
    """PII-free semantic lookup input.

    The raw query is intentionally absent. The host supplies an embedding and
    an exact identity/version-scoped key.
    """

    key: CacheKey
    embedding: tuple[float, ...] = Field(min_length=1, max_length=8_192)
    similarity_threshold: float = Field(ge=0, le=1)
    authoritative: bool = False
    top_k: int = Field(default=1, ge=1, le=100)

    @model_validator(mode="after")
    def _finite_embedding(self) -> SemanticQuery:
        if any(
            value != value or value in (float("inf"), float("-inf")) for value in self.embedding
        ):
            raise ValueError("semantic embeddings must contain finite values")
        return self


class SemanticCandidate(ImmutableModel):
    """One vector backend candidate with an opaque exact key."""

    key: CacheKey
    payload: bytes
    similarity: float = Field(ge=0, le=1)
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime = Field(default_factory=lambda: utc_now() + timedelta(hours=1))
    content_type: str = Field(default="application/json", min_length=1, max_length=128)
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _valid_lifetime(self) -> SemanticCandidate:
        if self.created_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("semantic cache timestamps must be timezone-aware")
        if self.expires_at <= self.created_at:
            raise ValueError("semantic cache expires_at must be after created_at")
        return self

    def is_expired(self, now: datetime) -> bool:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        return now >= self.expires_at


class SemanticDecision(ImmutableModel):
    """Content-free decision suitable for evaluation and observability."""

    mode: SemanticCacheMode
    would_hit: bool
    served: bool
    reason: str = Field(min_length=1, max_length=96, pattern=r"^[a-z0-9-]+$")
    similarity: float | None = Field(default=None, ge=0, le=1)
    candidate_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{12}$")


@runtime_checkable
class SemanticCacheBackend(Protocol):
    """Vector cache boundary; networking belongs in a provider adapter."""

    @property
    def name(self) -> str: ...

    def lookup(self, query: SemanticQuery) -> SemanticCandidate | None: ...

    def put(self, query: SemanticQuery, candidate: SemanticCandidate) -> None: ...

    def delete(self, key: CacheKey) -> bool: ...

    def invalidate_partition(self, key: CacheKey) -> int: ...

    def purge_expired(self, *, before: datetime | None = None) -> int: ...


class SemanticCacheResult(ImmutableModel):
    """Decoded semantic value, decision, and content-free cache outcome."""

    value: Any = None
    decision: SemanticDecision
    outcome: CacheOutcome


class SemanticCache:
    """Validate and observe semantic cache reads and persistent writes."""

    def __init__(
        self,
        backend: SemanticCacheBackend,
        *,
        codec: CacheCodec[Any] | None = None,
        validator: CacheValidationHook = accept_value,
        event_hook: CacheEventHook | None = None,
        authorize: CacheAuthorizer | None = None,
        evidence_provider: CacheEvidenceProvider | None = None,
        integration: CacheIntegration | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._backend = backend
        self._codec = codec or JsonCacheCodec()
        self._validator = validator
        self._event_hook = event_hook or (integration.event_hook if integration else noop_event)
        self._authorize = authorize or (integration.authorize if integration else None)
        self._evidence_provider = evidence_provider or (
            integration.evidence_provider if integration else no_evidence
        )
        self._clock = clock

    @property
    def backend_name(self) -> str:
        return self._backend.name

    def lookup(
        self,
        query: SemanticQuery,
        *,
        mode: SemanticCacheMode,
        validator: CacheValidationHook | None = None,
    ) -> SemanticCacheResult:
        """Look up a candidate, apply serving policy, decode, and validate it."""
        evidence = self._evidence()
        self._authorize_effect("cache:read", query.key, evidence)
        started = perf_counter()
        if mode is SemanticCacheMode.OFF:
            decision = decide_semantic_match(query, None, mode=mode)
            return self._result(
                query,
                decision,
                CacheStatus.BYPASS,
                evidence=evidence,
                started=started,
            )
        candidate = self._backend.lookup(query)
        if candidate is not None and candidate.is_expired(self._clock()):
            with contextlib.suppress(Exception):
                self._authorize_effect("cache:revoke", candidate.key, evidence)
                self._backend.delete(candidate.key)
            candidate = None
        decision = decide_semantic_match(query, candidate, mode=mode)
        if candidate is None or not decision.would_hit:
            status = CacheStatus.MISS if candidate is None else CacheStatus.BYPASS
            return self._result(
                query,
                decision,
                status,
                evidence=evidence,
                started=started,
            )
        try:
            value = self._codec.decode(candidate.payload)
        except Exception:
            with contextlib.suppress(Exception):
                self._authorize_effect("cache:revoke", candidate.key, evidence)
                self._backend.delete(candidate.key)
            rejected = decision.model_copy(update={"served": False, "reason": "decode-failed"})
            return self._result(
                query,
                rejected,
                CacheStatus.REJECTED,
                evidence=evidence,
                started=started,
            )
        entry = CacheEntry(
            key=candidate.key,
            payload=candidate.payload,
            created_at=candidate.created_at,
            expires_at=candidate.expires_at,
            content_type=candidate.content_type,
            metadata=candidate.metadata,
        )
        active_validator = validator or self._validator
        if not self._validate(active_validator, value, candidate.key, entry):
            rejected = decision.model_copy(update={"served": False, "reason": "validation-failed"})
            return self._result(
                query,
                rejected,
                CacheStatus.REJECTED,
                evidence=evidence,
                started=started,
            )
        return self._result(
            query,
            decision,
            CacheStatus.HIT if decision.served else CacheStatus.BYPASS,
            value=value,
            age_ms=max((self._clock() - candidate.created_at).total_seconds() * 1_000, 0),
            evidence=evidence,
            started=started,
        )

    def put(
        self,
        query: SemanticQuery,
        key: CacheKey,
        value: Any,
        *,
        ttl_seconds: int,
        metadata: dict[str, str] | None = None,
        validator: CacheValidationHook | None = None,
    ) -> SemanticCacheResult:
        """Persist a validated semantic candidate under an identity/version partition."""
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be positive")
        evidence = self._evidence()
        self._authorize_effect("cache:write", key, evidence)
        started = perf_counter()
        active_validator = validator or self._validator
        if not self._validate(active_validator, value, key, None):
            decision = SemanticDecision(
                mode=SemanticCacheMode.SHADOW,
                would_hit=False,
                served=False,
                reason="loaded-value-rejected",
            )
            return self._result(
                query,
                decision,
                CacheStatus.BYPASS,
                value=value,
                evidence=evidence,
                started=started,
            )
        created_at = self._clock()
        candidate = SemanticCandidate(
            key=key,
            payload=self._codec.encode(value),
            similarity=1.0,
            created_at=created_at,
            expires_at=created_at + timedelta(seconds=ttl_seconds),
            content_type=self._codec.content_type,
            metadata=metadata or {},
        )
        self._backend.put(query, candidate)
        decision = SemanticDecision(
            mode=SemanticCacheMode.SHADOW,
            would_hit=False,
            served=False,
            reason="stored",
        )
        return self._result(
            query,
            decision,
            CacheStatus.WRITE,
            value=value,
            evidence=evidence,
            started=started,
        )

    def delete(self, key: CacheKey) -> bool:
        evidence = self._evidence()
        self._authorize_effect("cache:revoke", key, evidence)
        started = perf_counter()
        removed = self._backend.delete(key)
        self._emit_revocation(key, removed, evidence, started)
        return removed

    def invalidate_partition(self, key: CacheKey) -> int:
        """Delete every candidate in one opaque identity/version partition."""
        evidence = self._evidence()
        self._authorize_effect("cache:revoke", key, evidence)
        started = perf_counter()
        removed = self._backend.invalidate_partition(key)
        self._emit_revocation(key, removed > 0, evidence, started)
        return removed

    def purge_expired(self, *, before: datetime | None = None) -> int:
        evidence = self._evidence()
        self._authorize_effect("cache:revoke-expired", None, evidence)
        return self._backend.purge_expired(before=before or self._clock())

    def _result(
        self,
        query: SemanticQuery,
        decision: SemanticDecision,
        status: CacheStatus,
        *,
        value: Any = None,
        age_ms: float | None = None,
        evidence: CacheEvidence | None = None,
        started: float,
    ) -> SemanticCacheResult:
        outcome = CacheOutcome(
            status=status,
            cache_class=query.key.cache_class,
            backend=self._backend.name,
            reason=decision.reason,
            key_digest=query.key.diagnostic_digest,
            age_ms=age_ms,
            latency_ms=max((perf_counter() - started) * 1_000, 0),
        )
        with contextlib.suppress(Exception):
            self._event_hook(
                CacheEvent(
                    operation=f"cache.semantic.{status.value}",
                    outcome=outcome,
                    evidence=evidence,
                )
            )
        return SemanticCacheResult(value=value, decision=decision, outcome=outcome)

    def _emit_revocation(
        self,
        key: CacheKey,
        removed: bool,
        evidence: CacheEvidence | None,
        started: float,
    ) -> None:
        outcome = CacheOutcome(
            status=CacheStatus.DELETED if removed else CacheStatus.MISS,
            cache_class=key.cache_class,
            backend=self._backend.name,
            reason="revoked" if removed else "not-found",
            key_digest=key.diagnostic_digest,
            latency_ms=max((perf_counter() - started) * 1_000, 0),
        )
        with contextlib.suppress(Exception):
            self._event_hook(
                CacheEvent(
                    operation="cache.semantic.revocation",
                    outcome=outcome,
                    evidence=evidence,
                )
            )

    def _evidence(self) -> CacheEvidence | None:
        try:
            return self._evidence_provider()
        except Exception:
            return None

    def _authorize_effect(
        self,
        action: str,
        key: CacheKey | None,
        evidence: CacheEvidence | None,
    ) -> None:
        if self._authorize is not None:
            self._authorize(action, key, evidence)

    @staticmethod
    def _validate(
        validator: CacheValidationHook,
        value: Any,
        key: CacheKey,
        entry: CacheEntry | None,
    ) -> bool:
        try:
            return bool(validator(value, key, entry))
        except Exception:
            return False


def decide_semantic_match(
    query: SemanticQuery,
    candidate: SemanticCandidate | None,
    *,
    mode: SemanticCacheMode,
) -> SemanticDecision:
    """Apply threshold, mode, and authoritative-output safety."""
    if mode is SemanticCacheMode.OFF:
        return SemanticDecision(
            mode=mode,
            would_hit=False,
            served=False,
            reason="semantic-cache-disabled",
        )
    if candidate is None:
        return SemanticDecision(
            mode=mode,
            would_hit=False,
            served=False,
            reason="no-candidate",
        )
    if candidate.similarity < query.similarity_threshold:
        return SemanticDecision(
            mode=mode,
            would_hit=False,
            served=False,
            reason="below-similarity-threshold",
            similarity=candidate.similarity,
            candidate_digest=candidate.key.diagnostic_digest,
        )
    if query.authoritative:
        return SemanticDecision(
            mode=mode,
            would_hit=True,
            served=False,
            reason="authoritative-output-refused",
            similarity=candidate.similarity,
            candidate_digest=candidate.key.diagnostic_digest,
        )
    return SemanticDecision(
        mode=mode,
        would_hit=True,
        served=mode is SemanticCacheMode.SERVE,
        reason="shadow-hit" if mode is SemanticCacheMode.SHADOW else "served-hit",
        similarity=candidate.similarity,
        candidate_digest=candidate.key.diagnostic_digest,
    )
