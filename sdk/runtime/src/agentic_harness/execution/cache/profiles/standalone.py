"""Dependency-light local profile for tests and standalone consumers."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.cache.backends.local import (
    InMemoryCacheBackend,
    InMemorySemanticBackend,
)
from agentic_harness.execution.cache.exact.service import ExactCache
from agentic_harness.execution.cache.integrations.context import CacheIntegration
from agentic_harness.execution.cache.semantic.service import SemanticCache


@dataclass(frozen=True, slots=True)
class StandaloneCacheProfile:
    """Compose bounded local backends, optionally with host controls."""

    integration: CacheIntegration | None = None

    def exact_cache(self) -> ExactCache:
        return ExactCache(InMemoryCacheBackend(), integration=self.integration)

    def semantic_cache(self) -> SemanticCache:
        return SemanticCache(InMemorySemanticBackend(), integration=self.integration)
