"""Cleanup ports and registry."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from agentic_harness_delivery.deployment.contracts.resources import ResourceKind, ResourceRef
from agentic_harness_delivery.deployment.integrations import AuthorizationContext


@dataclass(frozen=True, slots=True)
class CleanupContext:
    """Execution context supplied to one resource cleaner."""

    authorization: AuthorizationContext
    hard: bool
    protected_kms_keys: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """Descriptions of exact resources removed or deliberately preserved."""

    descriptions: tuple[str, ...] = ()
    provider_request_ids: tuple[str, ...] = ()
    poll_attempts: int = 0


@runtime_checkable
class ResourceCleaner(Protocol):
    """One resource-family cleanup adapter."""

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult: ...


class CallableCleaner:
    """Adapt a host-owned cleanup callable to the reusable cleaner protocol."""

    def __init__(
        self,
        callback: Callable[
            [ResourceRef, CleanupContext],
            CleanupResult | list[str] | tuple[str, ...],
        ],
    ) -> None:
        self._callback = callback

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        result = self._callback(resource, context)
        return result if isinstance(result, CleanupResult) else CleanupResult(tuple(result))


class CleanerRegistry:
    """Exact resource-kind to cleaner mapping with explicit host overrides."""

    def __init__(self, cleaners: dict[ResourceKind, ResourceCleaner] | None = None) -> None:
        self._cleaners = dict(cleaners or {})

    def register(self, kind: ResourceKind, cleaner: ResourceCleaner) -> None:
        self._cleaners[kind] = cleaner

    def cleaner_for(self, kind: ResourceKind) -> ResourceCleaner:
        try:
            return self._cleaners[kind]
        except KeyError as exc:
            raise ValueError(
                f"no cleanup adapter registered for resource kind '{kind.value}'"
            ) from exc
