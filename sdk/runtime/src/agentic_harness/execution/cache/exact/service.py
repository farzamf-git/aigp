"""Exact cache-aside service with validation, coalescing, and telemetry."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import datetime, timedelta
from time import perf_counter
from typing import Any

from agentic_harness.execution.cache.contracts.models import (
    CacheEntry,
    CacheEvent,
    CacheEvidence,
    CacheKey,
    CacheOutcome,
    CachePolicy,
    CacheStatus,
    ImmutableModel,
    utc_now,
)
from agentic_harness.execution.cache.contracts.protocols import (
    CacheAuthorizer,
    CacheBackend,
    CacheCodec,
    CacheEventHook,
    CacheEvidenceProvider,
    CacheValidationHook,
    accept_value,
    no_evidence,
    noop_event,
)
from agentic_harness.execution.cache.coordination.singleflight import SingleFlight
from agentic_harness.execution.cache.exact.codecs import JsonCacheCodec
from agentic_harness.execution.cache.integrations.context import CacheIntegration


class ExactCacheResult(ImmutableModel):
    """A caller value paired with its content-free cache outcome."""

    value: Any = None
    outcome: CacheOutcome


class ExactCache:
    """Cache-aside orchestration over a provider-neutral exact backend."""

    def __init__(
        self,
        backend: CacheBackend,
        *,
        codec: CacheCodec[Any] | None = None,
        validator: CacheValidationHook = accept_value,
        event_hook: CacheEventHook | None = None,
        authorize: CacheAuthorizer | None = None,
        evidence_provider: CacheEvidenceProvider | None = None,
        integration: CacheIntegration | None = None,
        singleflight: SingleFlight | None = None,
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
        self._singleflight = singleflight or SingleFlight()
        self._clock = clock

    @property
    def backend_name(self) -> str:
        return self._backend.name

    def get(
        self,
        key: CacheKey,
        policy: CachePolicy,
        *,
        validator: CacheValidationHook | None = None,
    ) -> ExactCacheResult:
        """Read, decode, and optionally validate one exact cache entry."""
        self._check_policy(key, policy)
        evidence = self._evidence()
        self._authorize_effect("cache:read", key, evidence)
        started = perf_counter()
        if not policy.enabled:
            return self._result(
                key,
                CacheStatus.BYPASS,
                "policy-disabled",
                evidence=evidence,
                started=started,
            )
        entry = self._backend.get(key)
        if entry is None:
            return self._result(
                key,
                CacheStatus.MISS,
                "not-found",
                evidence=evidence,
                started=started,
            )
        try:
            value = self._codec.decode(entry.payload)
        except Exception:
            with contextlib.suppress(Exception):
                self._authorize_effect("cache:revoke", key, evidence)
                self._backend.delete(key)
            return self._result(
                key,
                CacheStatus.REJECTED,
                "decode-failed",
                evidence=evidence,
                started=started,
            )
        active_validator = validator or self._validator
        if policy.validate_hits and not self._validate(active_validator, value, key, entry):
            with contextlib.suppress(Exception):
                self._authorize_effect("cache:revoke", key, evidence)
                self._backend.delete(key)
            return self._result(
                key,
                CacheStatus.REJECTED,
                "validation-failed",
                evidence=evidence,
                started=started,
            )
        age_ms = max((self._clock() - entry.created_at).total_seconds() * 1_000, 0)
        return self._result(
            key,
            CacheStatus.HIT,
            "validated-hit",
            value=value,
            age_ms=age_ms,
            evidence=evidence,
            started=started,
        )

    def put(
        self,
        key: CacheKey,
        policy: CachePolicy,
        value: Any,
        *,
        metadata: dict[str, str] | None = None,
        validator: CacheValidationHook | None = None,
    ) -> ExactCacheResult:
        """Validate, encode, and write one value."""
        self._check_policy(key, policy)
        evidence = self._evidence()
        self._authorize_effect("cache:write", key, evidence)
        started = perf_counter()
        if not policy.enabled:
            return self._result(
                key,
                CacheStatus.BYPASS,
                "policy-disabled",
                value=value,
                evidence=evidence,
                started=started,
            )
        active_validator = validator or self._validator
        if not self._validate(active_validator, value, key, None):
            return self._result(
                key,
                CacheStatus.BYPASS,
                "loaded-value-rejected",
                value=value,
                evidence=evidence,
                started=started,
            )
        payload = self._codec.encode(value)
        if len(payload) > policy.max_entry_bytes:
            return self._result(
                key,
                CacheStatus.BYPASS,
                "entry-too-large",
                value=value,
                evidence=evidence,
                started=started,
            )
        created_at = self._clock()
        entry = CacheEntry(
            key=key,
            payload=payload,
            created_at=created_at,
            expires_at=created_at + timedelta(seconds=policy.ttl_seconds),
            content_type=self._codec.content_type,
            metadata=metadata or {},
        )
        self._backend.put(entry)
        return self._result(
            key,
            CacheStatus.WRITE,
            "stored",
            value=value,
            evidence=evidence,
            started=started,
        )

    def get_or_load(
        self,
        key: CacheKey,
        policy: CachePolicy,
        loader: Callable[[], Any],
        *,
        metadata: dict[str, str] | None = None,
        hit_validator: CacheValidationHook | None = None,
        cache_loaded: CacheValidationHook | None = None,
    ) -> ExactCacheResult:
        """Return a hit or load one authoritative value and cache it safely."""
        initial = self.get(key, policy, validator=hit_validator)
        if initial.outcome.status is CacheStatus.HIT:
            return initial
        if not policy.enabled:
            return self.bypass(key, loader(), "policy-disabled")

        def load_once() -> ExactCacheResult:
            raced = self.get(key, policy, validator=hit_validator)
            if raced.outcome.status is CacheStatus.HIT:
                return raced
            value = loader()
            return self.put(
                key,
                policy,
                value,
                metadata=metadata,
                validator=cache_loaded or hit_validator,
            )

        if not policy.coalesce_misses:
            return load_once()
        result, coalesced = self._singleflight.do(key.storage_key, load_once)
        if not coalesced:
            return result
        return result.model_copy(
            update={"outcome": result.outcome.model_copy(update={"coalesced": True})}
        )

    def delete(self, key: CacheKey) -> CacheOutcome:
        evidence = self._evidence()
        self._authorize_effect("cache:revoke", key, evidence)
        started = perf_counter()
        removed = self._backend.delete(key)
        return self._result(
            key,
            CacheStatus.DELETED if removed else CacheStatus.MISS,
            "deleted" if removed else "not-found",
            operation="cache.revocation",
            evidence=evidence,
            started=started,
        ).outcome

    def bypass(
        self,
        key: CacheKey,
        value: Any,
        reason: str,
        *,
        started: float | None = None,
    ) -> ExactCacheResult:
        """Return and observe a deliberate cache bypass."""
        evidence = self._evidence()
        return self._result(
            key,
            CacheStatus.BYPASS,
            reason,
            value=value,
            evidence=evidence,
            started=started or perf_counter(),
        )

    def _result(
        self,
        key: CacheKey,
        status: CacheStatus,
        reason: str,
        *,
        value: Any = None,
        age_ms: float | None = None,
        operation: str | None = None,
        evidence: CacheEvidence | None = None,
        started: float,
    ) -> ExactCacheResult:
        outcome = CacheOutcome(
            status=status,
            cache_class=key.cache_class,
            backend=self._backend.name,
            reason=reason,
            key_digest=key.diagnostic_digest,
            age_ms=age_ms,
            latency_ms=max((perf_counter() - started) * 1_000, 0),
        )
        self._emit(
            CacheEvent(
                operation=operation or f"cache.{status.value}",
                outcome=outcome,
                evidence=evidence,
            )
        )
        return ExactCacheResult(value=value, outcome=outcome)

    def _emit(self, event: CacheEvent) -> None:
        with contextlib.suppress(Exception):
            self._event_hook(event)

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

    @staticmethod
    def _check_policy(key: CacheKey, policy: CachePolicy) -> None:
        if key.cache_class is not policy.cache_class:
            raise ValueError("cache key class does not match cache policy class")
