from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.execution.cache import (
    CacheClass,
    CacheKeyFactory,
    CacheScope,
    CacheStatus,
    InMemorySemanticBackend,
    SemanticCache,
    SemanticCacheMode,
    SemanticCandidate,
    SemanticQuery,
)

SECRET = b"s" * 32


def _key(
    *,
    cache_class: CacheClass = CacheClass.SEMANTIC,
    namespace: str = "advisory",
    material: str = "partition",
):
    return CacheKeyFactory(SECRET).build(
        cache_class=cache_class,
        scope=CacheScope.public(namespace),
        material={"value": material},
    )


def _query(
    *,
    key=None,
    embedding: tuple[float, ...] = (1.0, 0.0),
) -> SemanticQuery:
    return SemanticQuery(
        key=key or _key(),
        embedding=embedding,
        similarity_threshold=0.5,
    )


def _candidate(
    *,
    material: str = "candidate",
    now: datetime,
    ttl: timedelta = timedelta(minutes=5),
) -> SemanticCandidate:
    return SemanticCandidate(
        key=_key(cache_class=CacheClass.RETRIEVAL, material=material),
        payload=b'{"answer":"cached"}',
        similarity=0.0,
        created_at=now,
        expires_at=now + ttl,
    )


def test_lookup_scores_best_candidate_and_isolates_partitions() -> None:
    now = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)
    backend = InMemorySemanticBackend(clock=lambda: now)
    query = _query()
    backend.put(query, _candidate(material="orthogonal", now=now))
    backend.put(
        _query(embedding=(0.0, 1.0)),
        _candidate(material="parallel", now=now),
    )

    match = backend.lookup(query)
    assert match is not None
    assert match.key == _candidate(material="orthogonal", now=now).key
    assert match.similarity == pytest.approx(1.0)

    isolated = _query(key=_key(material="different-partition"))
    assert backend.lookup(isolated) is None


def test_same_candidate_key_can_exist_in_multiple_partitions() -> None:
    now = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)
    backend = InMemorySemanticBackend(clock=lambda: now)
    first_query = _query(key=_key(material="partition-a"))
    second_query = _query(key=_key(material="partition-b"))
    candidate = _candidate(now=now)

    backend.put(first_query, candidate)
    backend.put(second_query, candidate)

    assert backend.entry_count == 2
    assert backend.lookup(first_query) is not None
    assert backend.lookup(second_query) is not None
    assert backend.delete(candidate.key) is True
    assert backend.entry_count == 0


def test_lookup_rejects_embedding_dimension_mismatch() -> None:
    now = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)
    backend = InMemorySemanticBackend(clock=lambda: now)
    backend.put(_query(), _candidate(now=now))

    with pytest.raises(ValueError, match="zip\\(\\) argument"):
        backend.lookup(_query(embedding=(1.0, 0.0, 0.0)))


def test_zero_norm_vectors_fail_safe_through_semantic_cache() -> None:
    now = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)
    backend = InMemorySemanticBackend(clock=lambda: now)
    backend.put(_query(), _candidate(now=now))
    zero_query = _query(embedding=(0.0, 0.0)).model_copy(update={"similarity_threshold": 0.0})

    result = SemanticCache(backend, clock=lambda: now).lookup(
        zero_query,
        mode=SemanticCacheMode.SERVE,
    )
    assert result.outcome.status is CacheStatus.MISS
    assert result.decision.served is False

    with pytest.raises(ValueError, match="non-zero norm"):
        backend.put(zero_query, _candidate(material="zero", now=now))


def test_expiry_lru_delete_invalidation_and_purge() -> None:
    now = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)
    backend = InMemorySemanticBackend(max_entries=2, clock=lambda: now)
    query = _query()
    first = _candidate(material="first", now=now)
    second = _candidate(material="second", now=now)
    third = _candidate(material="third", now=now)

    backend.put(query, first)
    backend.put(query, second)
    backend.put(query, third)
    assert backend.entry_count == 2
    assert backend.delete(first.key) is False
    assert backend.delete(second.key) is True

    backend.put(query, second)
    assert backend.invalidate_partition(query.key) == 2
    assert backend.entry_count == 0

    expired = _candidate(material="expired", now=now - timedelta(minutes=10))
    backend.put(query, expired)
    assert backend.lookup(query) is None
    assert backend.entry_count == 0

    future = _candidate(material="future", now=now)
    backend.put(query, future)
    assert backend.purge_expired(before=now + timedelta(minutes=10)) == 1
    assert backend.entry_count == 0


def test_constructor_and_clear_enforce_bounds() -> None:
    with pytest.raises(ValueError, match="max_entries must be positive"):
        InMemorySemanticBackend(max_entries=0)

    now = datetime(2026, 9, 8, 12, 0, tzinfo=UTC)
    backend = InMemorySemanticBackend(clock=lambda: now)
    backend.put(_query(), _candidate(now=now))
    backend.clear()
    assert backend.entry_count == 0
