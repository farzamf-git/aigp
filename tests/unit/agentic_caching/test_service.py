from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.execution.cache import (
    CacheClass,
    CacheEntry,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    CacheStatus,
    ExactCache,
    InMemoryCacheBackend,
)

SECRET = b"d" * 32


class _CountingLock:
    """Signal after every concurrent caller has entered SingleFlight once."""

    def __init__(self, expected_acquisitions: int) -> None:
        self._lock = threading.Lock()
        self._expected_acquisitions = expected_acquisitions
        self._acquisitions = 0
        self.all_callers_entered = threading.Event()

    def __enter__(self):
        self._lock.acquire()
        self._acquisitions += 1
        if self._acquisitions == self._expected_acquisitions:
            self.all_callers_entered.set()
        return self

    def __exit__(self, *_args) -> None:
        self._lock.release()


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 9, 2, tzinfo=UTC)

    def __call__(self):
        return self.now


def make_key(cache_class: CacheClass = CacheClass.EXTRACTION):
    return CacheKeyFactory(SECRET).build(
        cache_class=cache_class,
        scope=CacheScope.public("exact"),
        material={"document": "sha", "schema": "v1"},
    )


def make_policy(
    cache_class: CacheClass = CacheClass.EXTRACTION,
    **updates,
) -> CachePolicy:
    return CachePolicy(cache_class=cache_class, ttl_seconds=60, **updates)


def test_exact_cache_miss_write_hit_expiry_and_delete() -> None:
    clock = Clock()
    events = []
    backend = InMemoryCacheBackend(clock=clock)
    cache = ExactCache(backend, clock=clock, event_hook=events.append)
    key = make_key()
    calls = 0

    def load():
        nonlocal calls
        calls += 1
        return {"decision": "advisory"}

    first = cache.get_or_load(key, make_policy(), load)
    second = cache.get_or_load(key, make_policy(), load)
    assert first.outcome.status is CacheStatus.WRITE
    assert second.outcome.status is CacheStatus.HIT
    assert second.value == {"decision": "advisory"}
    assert calls == 1
    assert all(event.outcome.key_digest == key.diagnostic_digest for event in events)

    clock.now += timedelta(seconds=61)
    third = cache.get_or_load(key, make_policy(), load)
    assert third.outcome.status is CacheStatus.WRITE
    assert calls == 2
    assert cache.delete(key).status is CacheStatus.DELETED
    assert cache.delete(key).status is CacheStatus.MISS


def test_disabled_policy_bypasses_but_still_loads() -> None:
    cache = ExactCache(InMemoryCacheBackend())
    calls = 0

    def load():
        nonlocal calls
        calls += 1
        return "source"

    result = cache.get_or_load(make_key(), make_policy(enabled=False), load)
    assert result.value == "source"
    assert result.outcome.status is CacheStatus.BYPASS
    assert result.outcome.reason == "policy-disabled"
    assert calls == 1


def test_hit_validation_failure_deletes_and_reloads() -> None:
    clock = Clock()
    backend = InMemoryCacheBackend(clock=clock)
    key = make_key()
    invalid = CacheEntry(
        key=key,
        payload=b'{"schema":"old"}',
        created_at=clock.now,
        expires_at=clock.now + timedelta(minutes=5),
    )
    backend.put(invalid)
    cache = ExactCache(backend, clock=clock)

    result = cache.get_or_load(
        key,
        make_policy(),
        lambda: {"schema": "current"},
        hit_validator=lambda value, _key, _entry: value["schema"] == "current",
    )
    assert result.value == {"schema": "current"}
    assert result.outcome.status is CacheStatus.WRITE
    assert cache.get(key, make_policy()).value == {"schema": "current"}


def test_loaded_validation_and_size_refusals_return_source_value() -> None:
    cache = ExactCache(InMemoryCacheBackend())
    key = make_key()
    rejected = cache.get_or_load(
        key,
        make_policy(),
        lambda: {"unsafe": True},
        cache_loaded=lambda *_args: False,
    )
    assert rejected.outcome.reason == "loaded-value-rejected"
    assert rejected.value == {"unsafe": True}
    assert cache.get(key, make_policy()).outcome.status is CacheStatus.MISS

    oversized = cache.get_or_load(
        key,
        make_policy(max_entry_bytes=4),
        lambda: {"large": "payload"},
    )
    assert oversized.outcome.reason == "entry-too-large"
    assert oversized.value == {"large": "payload"}


def test_decode_failure_is_rejected_and_removed() -> None:
    clock = Clock()
    backend = InMemoryCacheBackend(clock=clock)
    key = make_key()
    backend.put(
        CacheEntry(
            key=key,
            payload=b"{not-json",
            created_at=clock.now,
            expires_at=clock.now + timedelta(minutes=5),
        )
    )
    result = ExactCache(backend, clock=clock).get(key, make_policy())
    assert result.outcome.status is CacheStatus.REJECTED
    assert result.outcome.reason == "decode-failed"
    assert backend.get(key) is None


def test_event_hook_failure_is_fail_open() -> None:
    cache = ExactCache(
        InMemoryCacheBackend(),
        event_hook=lambda _event: (_ for _ in ()).throw(RuntimeError("telemetry")),
    )
    result = cache.get_or_load(make_key(), make_policy(), lambda: "value")
    assert result.value == "value"


def test_policy_class_must_match_key() -> None:
    cache = ExactCache(InMemoryCacheBackend())
    with pytest.raises(ValueError, match="does not match"):
        cache.get(make_key(CacheClass.TOOL), make_policy(CacheClass.EXTRACTION))


def test_exact_cache_coalesces_source_loads() -> None:
    cache = ExactCache(InMemoryCacheBackend())
    counting_lock = _CountingLock(expected_acquisitions=8)
    cache._singleflight._lock = counting_lock
    key = make_key()
    calls = 0
    lock = threading.Lock()

    def load():
        nonlocal calls
        with lock:
            calls += 1
        assert counting_lock.all_callers_entered.wait(timeout=5)
        return {"value": 42}

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: cache.get_or_load(key, make_policy(), load), range(8)))
    assert calls == 1
    assert {result.value["value"] for result in results} == {42}
    assert sum(result.outcome.coalesced for result in results) == 7
