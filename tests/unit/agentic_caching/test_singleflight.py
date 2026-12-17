from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentic_harness.execution.cache import AsyncSingleFlight, SingleFlight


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


def test_singleflight_coalesces_concurrent_callers() -> None:
    flight = SingleFlight()
    counting_lock = _CountingLock(expected_acquisitions=8)
    flight._lock = counting_lock
    lock = threading.Lock()
    calls = 0

    def load() -> str:
        nonlocal calls
        with lock:
            calls += 1
        assert counting_lock.all_callers_entered.wait(timeout=5)
        return "value"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: flight.do("same-key", load), range(8)))

    assert {result for result, _ in results} == {"value"}
    assert calls == 1
    assert sum(coalesced for _, coalesced in results) == 7


def test_singleflight_propagates_failures_and_allows_retry() -> None:
    flight = SingleFlight()
    with pytest.raises(RuntimeError, match="source failed"):
        flight.do("key", lambda: (_ for _ in ()).throw(RuntimeError("source failed")))
    assert flight.do("key", lambda: "recovered") == ("recovered", False)


@pytest.mark.asyncio
async def test_async_singleflight_coalesces() -> None:
    flight = AsyncSingleFlight()
    calls = 0

    async def load() -> str:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.03)
        return "value"

    results = await asyncio.gather(*(flight.do("key", load) for _ in range(6)))
    assert calls == 1
    assert {value for value, _ in results} == {"value"}
    assert sum(coalesced for _, coalesced in results) == 5
