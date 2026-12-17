"""Synchronous and asynchronous single-flight request coalescing."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from typing import TypeVar

T = TypeVar("T")


class SingleFlight:
    """Share one synchronous computation among callers for the same key."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, Future[object]] = {}

    def do(self, key: str, function: Callable[[], T]) -> tuple[T, bool]:
        """Return ``(result, coalesced)`` and propagate the leader exception."""
        with self._lock:
            future = self._calls.get(key)
            leader = future is None
            if leader:
                future = Future()
                self._calls[key] = future
        assert future is not None
        if not leader:
            return future.result(), True  # type: ignore[return-value]
        try:
            result = function()
            future.set_result(result)
            return result, False
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self._lock:
                if self._calls.get(key) is future:
                    self._calls.pop(key, None)


class AsyncSingleFlight:
    """Share one asynchronous computation among callers for the same key."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._calls: dict[str, asyncio.Task[object]] = {}

    async def do(self, key: str, function: Callable[[], Awaitable[T]]) -> tuple[T, bool]:
        async with self._lock:
            task = self._calls.get(key)
            leader = task is None
            if leader:
                task = asyncio.create_task(function())
                self._calls[key] = task
        assert task is not None
        try:
            result = await asyncio.shield(task)
            return result, not leader  # type: ignore[return-value]
        finally:
            if leader and task.done():
                async with self._lock:
                    if self._calls.get(key) is task:
                        self._calls.pop(key, None)
