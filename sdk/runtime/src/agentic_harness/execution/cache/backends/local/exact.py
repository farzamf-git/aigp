"""Bounded process-local cache backend."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime

from agentic_harness.execution.cache.contracts.models import CacheEntry, CacheKey, utc_now


class InMemoryCacheBackend:
    """Thread-safe LRU backend bounded by entry count and approximate bytes."""

    name = "memory"

    def __init__(
        self,
        *,
        max_entries: int = 1_000,
        max_bytes: int = 64 * 1024 * 1024,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if max_entries < 1 or max_bytes < 1:
            raise ValueError("max_entries and max_bytes must be positive")
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._clock = clock
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, CacheEntry] = OrderedDict()
        self._size_bytes = 0

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._entries)

    @property
    def size_bytes(self) -> int:
        with self._lock:
            return self._size_bytes

    def get(self, key: CacheKey) -> CacheEntry | None:
        storage_key = key.storage_key
        with self._lock:
            entry = self._entries.get(storage_key)
            if entry is None:
                return None
            if entry.is_expired(self._clock()):
                self._remove(storage_key)
                return None
            self._entries.move_to_end(storage_key)
            return entry.model_copy(deep=True)

    def put(self, entry: CacheEntry) -> None:
        if entry.size_bytes > self._max_bytes:
            raise ValueError("cache entry exceeds backend max_bytes")
        storage_key = entry.key.storage_key
        with self._lock:
            if entry.is_expired(self._clock()):
                self._remove(storage_key)
                return
            self._remove(storage_key)
            stored = entry.model_copy(deep=True)
            self._entries[storage_key] = stored
            self._size_bytes += stored.size_bytes
            while len(self._entries) > self._max_entries or self._size_bytes > self._max_bytes:
                _, evicted = self._entries.popitem(last=False)
                self._size_bytes -= evicted.size_bytes

    def delete(self, key: CacheKey) -> bool:
        with self._lock:
            return self._remove(key.storage_key) is not None

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._size_bytes = 0

    def _remove(self, storage_key: str) -> CacheEntry | None:
        entry = self._entries.pop(storage_key, None)
        if entry is not None:
            self._size_bytes -= entry.size_bytes
        return entry
