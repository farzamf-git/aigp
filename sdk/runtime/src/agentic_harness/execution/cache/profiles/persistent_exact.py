"""A-la-carte profile for consumers that need persistent exact caching only."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.cache.contracts.protocols import CacheBackend
from agentic_harness.execution.cache.exact.service import ExactCache
from agentic_harness.execution.cache.integrations.context import CacheIntegration


@dataclass(frozen=True, slots=True)
class PersistentExactCacheProfile:
    """Compose one distributed exact backend with mandatory host controls."""

    backend: CacheBackend
    integration: CacheIntegration

    def exact_cache(self) -> ExactCache:
        return ExactCache(self.backend, integration=self.integration)
