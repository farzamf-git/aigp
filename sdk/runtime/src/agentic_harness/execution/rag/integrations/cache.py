"""Cache capability adapter for governed RAG retrieval results."""

from __future__ import annotations

from collections.abc import Callable

from agentic_harness.execution.cache import (
    CacheBackend,
    CacheClass,
    CacheIntegration,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    CacheStatus,
    ExactCache,
)
from agentic_harness.execution.rag.contracts import ProviderRetrievalResult

ScopeProvider = Callable[[], CacheScope]


class HarnessRetrievalCache:
    """Adapt the shared exact Cache capability to ``RetrievalCachePort``.

    The RAG core supplies an authorization- and revision-aware opaque key. This
    adapter adds the active private cache scope and delegates every read/write
    to ``ExactCache``. The required ``CacheIntegration`` therefore performs a
    fresh cache authorization before every backend operation.
    """

    def __init__(
        self,
        backend: CacheBackend,
        *,
        key_factory: CacheKeyFactory,
        scope_provider: ScopeProvider,
        integration: CacheIntegration,
        policy: CachePolicy | None = None,
    ) -> None:
        self._key_factory = key_factory
        self._scope_provider = scope_provider
        self._policy = policy or CachePolicy(
            cache_class=CacheClass.RETRIEVAL,
            ttl_seconds=300,
            validate_hits=True,
            coalesce_misses=False,
        )
        if self._policy.cache_class is not CacheClass.RETRIEVAL:
            raise ValueError("RAG retrieval cache requires CacheClass.RETRIEVAL")
        self._cache = ExactCache(
            backend,
            integration=integration,
            validator=_valid_provider_result,
        )

    def get(self, key: str) -> ProviderRetrievalResult | None:
        """Read and validate one normalized provider result."""

        result = self._cache.get(self._cache_key(key), self._policy)
        if result.outcome.status is not CacheStatus.HIT:
            return None
        try:
            return ProviderRetrievalResult.model_validate(result.value)
        except Exception:
            return None

    def put(self, key: str, result: ProviderRetrievalResult) -> None:
        """Write one normalized provider result after fresh authorization."""

        self._cache.put(
            self._cache_key(key),
            self._policy,
            result,
            metadata={"rag_schema": "provider-retrieval-result-v1"},
        )

    def delete(self, key: str) -> None:
        """Revoke one retrieval entry through the shared cache boundary."""

        self._cache.delete(self._cache_key(key))

    def _cache_key(self, opaque_rag_key: str):
        if not opaque_rag_key.startswith("rag:v1:") or len(opaque_rag_key) != 71:
            raise ValueError("RAG cache key must be the canonical opaque v1 key")
        return self._key_factory.build(
            cache_class=CacheClass.RETRIEVAL,
            scope=self._scope_provider(),
            material={
                "rag_cache_key": opaque_rag_key,
                "rag_cache_contract": "provider-retrieval-result-v1",
            },
        )


def _valid_provider_result(value, _key, _entry) -> bool:
    try:
        ProviderRetrievalResult.model_validate(value)
    except Exception:
        return False
    return True


__all__ = ["HarnessRetrievalCache", "ScopeProvider"]
