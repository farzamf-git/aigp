"""Dependency-inversion boundaries for storage, codecs, and host hooks."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, TypeVar, runtime_checkable

from agentic_harness.execution.cache.contracts.models import (
    CacheEntry,
    CacheEvent,
    CacheEvidence,
    CacheKey,
)

T = TypeVar("T")


@runtime_checkable
class CacheBackend(Protocol):
    """Exact cache storage using opaque keys and serialized entries."""

    @property
    def name(self) -> str: ...

    def get(self, key: CacheKey) -> CacheEntry | None: ...

    def put(self, entry: CacheEntry) -> None: ...

    def delete(self, key: CacheKey) -> bool: ...


@runtime_checkable
class CacheCodec(Protocol[T]):
    """Safe application value serialization boundary."""

    @property
    def content_type(self) -> str: ...

    def encode(self, value: T) -> bytes: ...

    def decode(self, payload: bytes) -> T: ...


CacheEventHook = Callable[[CacheEvent], None]
CacheValidationHook = Callable[[Any, CacheKey, CacheEntry | None], bool]
CacheEvidenceProvider = Callable[[], CacheEvidence | None]


@runtime_checkable
class CacheAuthorizer(Protocol):
    """Authorize an exact cache effect before its backend is touched."""

    def __call__(
        self,
        action: str,
        key: CacheKey | None,
        evidence: CacheEvidence | None,
    ) -> None: ...


def noop_event(_event: CacheEvent) -> None:
    """Default event hook."""


def no_evidence() -> CacheEvidence | None:
    """Default evidence provider for standalone cache adoption."""

    return None


def accept_value(_value: Any, _key: CacheKey, _entry: CacheEntry | None) -> bool:
    """Default validation hook."""
    return True
