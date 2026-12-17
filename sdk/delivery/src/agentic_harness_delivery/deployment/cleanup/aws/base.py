"""Base adapters over the compatibility sweeper."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_harness_delivery.deployment.cleanup.protocols import CleanupContext, CleanupResult
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef


class SweeperCleaner:
    """Invoke one exact-resource public sweeper method."""

    def __init__(
        self,
        operation: Callable[..., list[str]],
        *,
        strict_in_hard: bool = False,
    ) -> None:
        self._operation = operation
        self._strict_in_hard = strict_in_hard

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        kwargs: dict[str, Any] = {}
        if self._strict_in_hard:
            kwargs["strict"] = context.hard
        return CleanupResult(tuple(self._operation(resource.name, resource.region, **kwargs)))
