"""Generic models and ports for prompt optimization candidates."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.contracts import ImmutableSchema, SafeReference
from agentic_harness.shared.prompts.artifacts.models import PromptArtifact


class PromptOptimizationCandidate(ImmutableSchema):
    """An immutable candidate plus opaque optimization provenance."""

    artifact: PromptArtifact
    references: tuple[SafeReference, ...] = ()


@runtime_checkable
class PromptOptimizationProvider(Protocol):
    """Produce a candidate without controlling publication or activation."""

    def candidate(self, name: str) -> PromptOptimizationCandidate | None:
        """Return a candidate for host evaluation, or ``None``."""

        ...


__all__ = ["PromptOptimizationCandidate", "PromptOptimizationProvider"]
