"""A memoized singleton accessor for a loaded settings object.

Most applications want to load their settings once and reuse the instance.
``cached_loader`` wraps a zero-arg loader function in an ``lru_cache`` and
returns both the cached getter and its ``cache_clear`` so tests can force a
fresh load after mutating the environment.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import TypeVar

_T = TypeVar("_T")


def cached_loader(loader: Callable[[], _T]) -> tuple[Callable[[], _T], Callable[[], None]]:
    """Return ``(getter, clear)`` memoizing a zero-arg ``loader``.

    ``getter()`` returns the cached result (loading on first call); ``clear()``
    evicts the cache so the next ``getter()`` reloads — useful in tests that set
    environment variables and want a fresh settings instance.
    """
    cached = lru_cache(maxsize=1)(loader)
    return cached, cached.cache_clear
