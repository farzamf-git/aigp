"""Opaque references to immutable prompt content."""

from __future__ import annotations

from pydantic import computed_field

from agentic_harness.shared.contracts import ImmutableSchema


class PromptReference(ImmutableSchema):
    """A stampable prompt pointer that never carries prompt text."""

    name: str
    version: str
    sha256: str
    source: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def ref(self) -> str:
        """Return ``name/version@shorthash`` for evidence and bindings."""

        return f"{self.name}/{self.version}@{self.sha256[:12]}"


__all__ = ["PromptReference"]
