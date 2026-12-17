"""Request-scoped prompt bundle integration seam."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.artifacts.models import PromptArtifact


@runtime_checkable
class PromptBundleProvider(Protocol):
    """Resolve an optional request-scoped prompt override."""

    def resolve(self, name: str) -> PromptArtifact | None:
        """Return a request-scoped artifact or ``None``."""

        ...


__all__ = ["PromptBundleProvider"]
