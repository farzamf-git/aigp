"""Extension seam for host-owned prompt variable rendering."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable


@runtime_checkable
class PromptVariableRenderer(Protocol):
    """Render host-owned variables without coupling artifacts to an engine."""

    def render(self, text: str, variables: Mapping[str, object]) -> str:
        """Return rendered prompt text or raise a renderer-specific error."""

        ...


__all__ = ["PromptVariableRenderer"]
