"""Async-safe façade for blocking exact-cache services."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from agentic_harness.execution.cache.contracts.models import CacheKey, CacheOutcome, CachePolicy
from agentic_harness.execution.cache.contracts.protocols import CacheValidationHook
from agentic_harness.execution.cache.exact.service import ExactCache, ExactCacheResult


class AsyncExactCache:
    """Run a synchronous exact cache outside the event-loop thread.

    ``asyncio.to_thread`` propagates the active context, preserving host trace
    and identity context variables while keeping blocking provider SDK calls
    off async Runtime and Gateway loops.
    """

    def __init__(self, cache: ExactCache) -> None:
        self._cache = cache

    @property
    def backend_name(self) -> str:
        return self._cache.backend_name

    async def get(
        self,
        key: CacheKey,
        policy: CachePolicy,
        *,
        validator: CacheValidationHook | None = None,
    ) -> ExactCacheResult:
        return await asyncio.to_thread(self._cache.get, key, policy, validator=validator)

    async def put(
        self,
        key: CacheKey,
        policy: CachePolicy,
        value: Any,
        *,
        metadata: dict[str, str] | None = None,
        validator: CacheValidationHook | None = None,
    ) -> ExactCacheResult:
        return await asyncio.to_thread(
            self._cache.put,
            key,
            policy,
            value,
            metadata=metadata,
            validator=validator,
        )

    async def get_or_load(
        self,
        key: CacheKey,
        policy: CachePolicy,
        loader: Callable[[], Any],
        *,
        metadata: dict[str, str] | None = None,
        hit_validator: CacheValidationHook | None = None,
        cache_loaded: CacheValidationHook | None = None,
    ) -> ExactCacheResult:
        return await asyncio.to_thread(
            self._cache.get_or_load,
            key,
            policy,
            loader,
            metadata=metadata,
            hit_validator=hit_validator,
            cache_loaded=cache_loaded,
        )

    async def delete(self, key: CacheKey) -> CacheOutcome:
        return await asyncio.to_thread(self._cache.delete, key)
