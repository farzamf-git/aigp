"""Process-local concurrency limiter used by the standalone profile."""

from __future__ import annotations

from contextlib import contextmanager
from threading import BoundedSemaphore


class ConcurrencyLimiter:
    """Bounded, dependency-free admission control."""

    def __init__(self, maximum: int) -> None:
        if maximum < 1:
            raise ValueError("maximum must be >= 1")
        self._semaphore = BoundedSemaphore(maximum)

    @contextmanager
    def slot(self):
        self._semaphore.acquire()
        try:
            yield
        finally:
            self._semaphore.release()


__all__ = ["ConcurrencyLimiter"]
