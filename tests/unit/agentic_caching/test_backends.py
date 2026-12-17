from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentic_harness.execution.cache import (
    CacheClass,
    CacheEntry,
    CacheKeyFactory,
    CacheScope,
    DynamoDBCacheBackend,
    InMemoryCacheBackend,
    JsonCacheCodec,
)

SECRET = b"c" * 32


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class FakeTable:
    def __init__(self) -> None:
        self.items: dict[str, dict] = {}
        self.get_calls: list[dict] = []

    def get_item(self, **kwargs):
        self.get_calls.append(kwargs)
        item = self.items.get(kwargs["Key"]["pk"])
        return {"Item": dict(item)} if item else {}

    def put_item(self, *, Item):
        self.items[Item["pk"]] = dict(Item)
        return {}

    def delete_item(self, *, Key, ReturnValues=None):
        old = self.items.pop(Key["pk"], None)
        return {"Attributes": old} if old is not None and ReturnValues == "ALL_OLD" else {}


def key(index: int):
    return CacheKeyFactory(SECRET).build(
        cache_class=CacheClass.EXTRACTION,
        scope=CacheScope.public("documents"),
        material={"index": index},
    )


def entry(index: int, clock: Clock, *, payload: bytes = b"{}") -> CacheEntry:
    return CacheEntry(
        key=key(index),
        payload=payload,
        created_at=clock.now,
        expires_at=clock.now + timedelta(minutes=5),
    )


def test_memory_backend_enforces_lru_count_and_expiry() -> None:
    clock = Clock()
    backend = InMemoryCacheBackend(max_entries=2, max_bytes=10_000, clock=clock)
    backend.put(entry(1, clock))
    backend.put(entry(2, clock))
    assert backend.get(key(1)) is not None
    backend.put(entry(3, clock))

    assert backend.get(key(1)) is not None
    assert backend.get(key(2)) is None
    assert backend.get(key(3)) is not None
    assert backend.entry_count == 2

    clock.now += timedelta(minutes=6)
    assert backend.get(key(1)) is None
    assert backend.entry_count == 1


def test_memory_backend_bounds_bytes_and_returns_deep_copy() -> None:
    clock = Clock()
    backend = InMemoryCacheBackend(max_entries=10, max_bytes=500, clock=clock)
    stored = entry(1, clock, payload=b"x" * 20)
    backend.put(stored)
    fetched = backend.get(stored.key)
    assert fetched == stored
    assert fetched is not stored
    assert backend.size_bytes == stored.size_bytes

    with pytest.raises(ValueError, match="max_bytes"):
        backend.put(entry(2, clock, payload=b"x" * 1_000))


def test_json_codec_round_trips_safe_extended_types() -> None:
    codec = JsonCacheCodec()
    value = {
        "bytes": b"secret",
        "when": datetime(2026, 9, 2, tzinfo=UTC),
        "amount": Decimal("12.30"),
        "tags": {"a", "b"},
    }
    decoded = codec.decode(codec.encode(value))
    assert decoded == value


def test_dynamodb_backend_is_lazy_and_writes_ttl_native_types() -> None:
    clock = Clock()
    table = FakeTable()
    calls = 0

    def resource_factory():
        nonlocal calls
        calls += 1
        return SimpleNamespace(Table=lambda name: table if name == "cache-table" else None)

    backend = DynamoDBCacheBackend(
        "cache-table",
        resource_factory=resource_factory,
        clock=clock,
        consistent_read=True,
    )
    assert calls == 0
    stored = entry(1, clock)
    backend.put(stored)
    assert calls == 1
    item = table.items[stored.key.storage_key]
    assert isinstance(item["expires_at"], int)
    assert item["payload"] == b"{}"

    fetched = backend.get(stored.key)
    assert fetched == stored
    assert table.get_calls[-1]["ConsistentRead"] is True
    assert calls == 1
    assert backend.delete(stored.key)
    assert backend.get(stored.key) is None


def test_dynamodb_backend_checks_expiry_before_ttl_cleanup() -> None:
    clock = Clock()
    table = FakeTable()
    backend = DynamoDBCacheBackend("cache-table", table=table, clock=clock)
    stale = entry(1, clock)
    backend.put(stale)
    clock.now += timedelta(minutes=6)

    assert backend.get(stale.key) is None
    assert stale.key.storage_key not in table.items


def test_dynamodb_backend_accepts_decimal_epoch_values() -> None:
    clock = Clock()
    table = FakeTable()
    stored = entry(1, clock)
    table.items[stored.key.storage_key] = {
        "pk": stored.key.storage_key,
        "cache_class": stored.key.cache_class.value,
        "namespace": stored.key.namespace,
        "digest": stored.key.digest,
        "key_version": stored.key.key_version,
        "payload": b"{}",
        "content_type": "application/json",
        "metadata": {},
        "created_at": Decimal(str(int(stored.created_at.timestamp()))),
        "expires_at": Decimal(str(int(stored.expires_at.timestamp()))),
    }
    backend = DynamoDBCacheBackend("cache-table", table=table, clock=clock)
    assert backend.get(stored.key) == stored
