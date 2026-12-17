"""Cache seam for resolved immutable prompt artifacts."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.artifacts.models import PromptArtifact

PromptCacheKey = tuple[str, str]


@runtime_checkable
class PromptArtifactCache(Protocol):
    """Cache immutable artifacts by ``(name, version)``."""

    def get(self, key: PromptCacheKey) -> PromptArtifact | None:
        """Return a cached artifact when present."""

        ...

    def put(self, key: PromptCacheKey, artifact: PromptArtifact) -> None:
        """Store an immutable artifact."""

        ...

    def invalidate(self, key: PromptCacheKey) -> None:
        """Remove one artifact from the cache."""

        ...


class MemoryPromptArtifactCache:
    """Process-local cache preserving the resolver's historical behavior."""

    def __init__(self) -> None:
        self._artifacts: dict[PromptCacheKey, PromptArtifact] = {}

    def get(self, key: PromptCacheKey) -> PromptArtifact | None:
        """Return a cached artifact when present."""

        return self._artifacts.get(key)

    def put(self, key: PromptCacheKey, artifact: PromptArtifact) -> None:
        """Store an immutable artifact."""

        self._artifacts[key] = artifact

    def invalidate(self, key: PromptCacheKey) -> None:
        """Remove one cached artifact if present."""

        self._artifacts.pop(key, None)


__all__ = [
    "MemoryPromptArtifactCache",
    "PromptArtifactCache",
    "PromptCacheKey",
]
