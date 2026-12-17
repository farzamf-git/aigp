"""Provider-neutral evaluation gate for prompt lifecycle promotion."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.artifacts.models import PromptArtifact


@runtime_checkable
class PromptEvaluationGate(Protocol):
    """Decide whether a candidate prompt may be activated."""

    def approve(
        self,
        candidate: PromptArtifact,
        *,
        active: PromptArtifact | None = None,
    ) -> bool:
        """Return whether lifecycle orchestration may activate ``candidate``."""

        ...


__all__ = ["PromptEvaluationGate"]
