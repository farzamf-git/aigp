"""Composed and resolved prompt artifact models."""

from __future__ import annotations

from pydantic import computed_field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.prompts.artifacts.references import PromptReference


class PromptArtifact(ImmutableSchema):
    """Immutable prompt content plus version, source, and section manifest."""

    name: str
    version: str
    text: str
    sha256: str
    source: str
    sections: tuple[PromptReference, ...] = ()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ref(self) -> str:
        """Return ``name/version@shorthash`` for evidence and bindings."""

        return f"{self.name}/{self.version}@{self.sha256[:12]}"

    @property
    def agent(self) -> str:
        """Backward-compatible alias for :attr:`name`."""

        return self.name

    def reference(self) -> PromptReference:
        """Return this artifact's opaque reference."""

        return PromptReference(
            name=self.name,
            version=self.version,
            sha256=self.sha256,
            source=self.source,
        )


ResolvedPrompt = PromptArtifact

__all__ = ["PromptArtifact", "ResolvedPrompt"]
