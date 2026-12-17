"""Fail-closed production composition for reusable cache services."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.cache.contracts.backends import BackendRole, BackendRoleBindings
from agentic_harness.execution.cache.contracts.protocols import CacheBackend
from agentic_harness.execution.cache.exact.service import ExactCache
from agentic_harness.execution.cache.integrations.context import CacheIntegration
from agentic_harness.execution.cache.semantic.service import SemanticCache, SemanticCacheBackend


@dataclass(frozen=True, slots=True)
class ProductionCacheProfile:
    """Bind production backends to mandatory host controls.

    Application policy still decides eligibility, TTL, equivalence, and
    semantic serving mode. The profile only ensures every service gets the same
    authorizer, evidence provider, and event sink.
    """

    exact_backend: CacheBackend
    semantic_backend: SemanticCacheBackend
    integration: CacheIntegration
    bindings: BackendRoleBindings

    def __post_init__(self) -> None:
        exact = self.bindings.require(BackendRole.EXACT)
        semantic = self.bindings.require(BackendRole.SEMANTIC_RESPONSE)
        if exact.backend != self.exact_backend.name:
            raise ValueError("exact backend binding does not match the configured adapter")
        if semantic.backend != self.semantic_backend.name:
            raise ValueError("semantic backend binding does not match the configured adapter")
        if not exact.persistent or not exact.distributed:
            raise ValueError("production exact caching requires persistent distributed storage")
        if not semantic.distributed:
            raise ValueError("production semantic caching requires a distributed backend")

    def exact_cache(self) -> ExactCache:
        return ExactCache(self.exact_backend, integration=self.integration)

    def semantic_cache(self) -> SemanticCache:
        return SemanticCache(self.semantic_backend, integration=self.integration)
