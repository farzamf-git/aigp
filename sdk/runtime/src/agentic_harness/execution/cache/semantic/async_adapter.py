"""Async-safe façade for blocking semantic-cache services."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from agentic_harness.execution.cache.contracts.models import CacheKey
from agentic_harness.execution.cache.contracts.protocols import CacheValidationHook
from agentic_harness.execution.cache.semantic.service import (
    SemanticCache,
    SemanticCacheMode,
    SemanticCacheResult,
    SemanticQuery,
)


class AsyncSemanticCache:
    """Keep blocking vector clients outside async Runtime/Gateway loops."""

    def __init__(self, cache: SemanticCache) -> None:
        self._cache = cache

    @property
    def backend_name(self) -> str:
        return self._cache.backend_name

    async def lookup(
        self,
        query: SemanticQuery,
        *,
        mode: SemanticCacheMode,
        validator: CacheValidationHook | None = None,
    ) -> SemanticCacheResult:
        return await asyncio.to_thread(self._cache.lookup, query, mode=mode, validator=validator)

    async def put(
        self,
        query: SemanticQuery,
        key: CacheKey,
        value: Any,
        *,
        ttl_seconds: int,
        metadata: dict[str, str] | None = None,
        validator: CacheValidationHook | None = None,
    ) -> SemanticCacheResult:
        return await asyncio.to_thread(
            self._cache.put,
            query,
            key,
            value,
            ttl_seconds=ttl_seconds,
            metadata=metadata,
            validator=validator,
        )

    async def delete(self, key: CacheKey) -> bool:
        return await asyncio.to_thread(self._cache.delete, key)

    async def invalidate_partition(self, key: CacheKey) -> int:
        return await asyncio.to_thread(self._cache.invalidate_partition, key)

    async def purge_expired(self, *, before: datetime | None = None) -> int:
        return await asyncio.to_thread(self._cache.purge_expired, before=before)
