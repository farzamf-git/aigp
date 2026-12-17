"""Publication port for immutable prompt artifacts."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.artifacts.models import PromptArtifact
from agentic_harness.shared.prompts.lifecycle.versions import PromptVersionRecord


@runtime_checkable
class PromptPublisher(Protocol):
    """Publish a new immutable version without activating it."""

    def publish(self, artifact: PromptArtifact) -> PromptVersionRecord:
        """Publish and return its lifecycle record."""

        ...


__all__ = ["PromptPublisher"]
