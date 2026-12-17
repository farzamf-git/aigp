"""Bounded process-local semantic (vector) cache backend.

The in-memory counterpart to :class:`~agentic_harness.execution.cache.opensearch.OpenSearchServerlessSemanticBackend`,
mirroring :class:`~agentic_harness.execution.cache.memory.InMemoryCacheBackend` on the vector side.

It exists so :class:`~agentic_harness.execution.cache.semantic.SemanticCache`, ``decide_semantic_match``,
and the ``off``/``shadow``/``serve`` modes can be exercised in tests and local
development without an OpenSearch Serverless collection. It is a faithful
:class:`~agentic_harness.execution.cache.semantic.SemanticCacheBackend`, not a shortcut:

* it filters by the query's opaque identity/version partition
  (``partition_digest`` + ``namespace`` + ``cache_class``) **before** similarity,
  exactly as the OpenSearch adapter's ``filter`` clause does, so identity
  isolation is preserved;
* it enforces ``expires_at`` on read, dropping stale candidates like the AOSS
  ``expires_at`` range filter and ``SemanticCache`` itself;
* it normalizes cosine similarity into ``[0, 1]`` the same way the AOSS adapter
  maps its k-NN score, so ``similarity_threshold`` comparisons behave identically.

It is not for production: matching is a brute-force O(n) scan and state is
process-local and lost on restart. Use ``OpenSearchServerlessSemanticBackend``
where vectors must survive process replacement or be shared across runtimes.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime

from agentic_harness.execution.cache.contracts.models import CacheKey, utc_now
from agentic_harness.execution.cache.semantic.service import SemanticCandidate, SemanticQuery


def _cosine_similarity(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    """Return cosine similarity in ``[-1, 1]``.

    A zero-norm vector returns ``-1.0`` so normalization produces ``0.0`` and
    can never become an arbitrary threshold hit.
    """
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a, b in zip(left, right, strict=True):
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm <= 0.0 or right_norm <= 0.0:
        return -1.0
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


def _has_nonzero_norm(vector: tuple[float, ...]) -> bool:
    return any(value != 0.0 for value in vector)


class InMemorySemanticBackend:
    """Thread-safe, bounded, brute-force vector backend for tests and local dev.

    Candidates are stored under their own opaque ``candidate.key.storage_key`` and
    indexed by the write query's partition ``(partition_digest, namespace,
    cache_class)`` plus its embedding. ``lookup`` filters to the query's partition,
    drops expired candidates, ranks the survivors by cosine similarity, and
    returns the single best match with a ``[0, 1]``-normalized ``similarity`` for
    ``SemanticCache`` to threshold. Bounded by entry count with LRU eviction.
    """

    name = "memory-semantic"

    def __init__(
        self,
        *,
        max_entries: int = 1_000,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.RLock()
        # partition + candidate storage key -> stored record
        self._entries: OrderedDict[tuple[str, str, object, str], _StoredCandidate] = OrderedDict()

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._entries)

    def lookup(self, query: SemanticQuery) -> SemanticCandidate | None:
        if not _has_nonzero_norm(query.embedding):
            return None
        now = self._clock()
        best: SemanticCandidate | None = None
        best_similarity = float("-inf")
        with self._lock:
            for record_key, record in list(self._entries.items()):
                if record.candidate.is_expired(now):
                    self._entries.pop(record_key, None)
                    continue
                # Partition-first filter (identity/version isolation), exactly as
                # the OpenSearch adapter filters before k-NN scoring.
                if (
                    record.partition_digest != query.key.digest
                    or record.namespace != query.key.namespace
                    or record.cache_class != query.key.cache_class
                ):
                    continue
                raw = _cosine_similarity(query.embedding, record.embedding)
                if raw > best_similarity:
                    best_similarity = raw
                    normalized = max(0.0, min(1.0, (raw + 1.0) / 2.0))
                    best = record.candidate.model_copy(update={"similarity": normalized})
                    best_record_key = record_key
            if best is not None:
                self._entries.move_to_end(best_record_key)
        return best

    def put(self, query: SemanticQuery, candidate: SemanticCandidate) -> None:
        if not _has_nonzero_norm(query.embedding):
            raise ValueError("semantic embeddings must have non-zero norm")
        record_key = (
            query.key.digest,
            query.key.namespace,
            query.key.cache_class,
            candidate.key.storage_key,
        )
        record = _StoredCandidate(
            candidate=candidate,
            embedding=query.embedding,
            partition_digest=query.key.digest,
            namespace=query.key.namespace,
            cache_class=query.key.cache_class,
        )
        with self._lock:
            self._entries.pop(record_key, None)
            self._entries[record_key] = record
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def delete(self, key: CacheKey) -> bool:
        with self._lock:
            victims = [
                record_key
                for record_key, record in self._entries.items()
                if record.candidate.key.storage_key == key.storage_key
            ]
            for record_key in victims:
                self._entries.pop(record_key, None)
            return bool(victims)

    def invalidate_partition(self, key: CacheKey) -> int:
        with self._lock:
            victims = [
                record_key
                for record_key, record in self._entries.items()
                if record.partition_digest == key.digest
                and record.namespace == key.namespace
                and record.cache_class == key.cache_class
            ]
            for record_key in victims:
                self._entries.pop(record_key, None)
            return len(victims)

    def purge_expired(self, *, before: datetime | None = None) -> int:
        cutoff = before or self._clock()
        with self._lock:
            victims = [
                record_key
                for record_key, record in self._entries.items()
                if record.candidate.is_expired(cutoff)
            ]
            for record_key in victims:
                self._entries.pop(record_key, None)
            return len(victims)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class _StoredCandidate:
    """One stored candidate plus the write-time partition and embedding it was keyed by."""

    __slots__ = ("candidate", "embedding", "partition_digest", "namespace", "cache_class")

    def __init__(
        self,
        *,
        candidate: SemanticCandidate,
        embedding: tuple[float, ...],
        partition_digest: str,
        namespace: str,
        cache_class: object,
    ) -> None:
        self.candidate = candidate
        self.embedding = embedding
        self.partition_digest = partition_digest
        self.namespace = namespace
        self.cache_class = cache_class
