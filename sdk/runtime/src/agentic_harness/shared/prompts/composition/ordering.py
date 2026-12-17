"""Section-ordering seam for deterministic prompt composition."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.artifacts.sections import PromptSection


@runtime_checkable
class PromptSectionOrder(Protocol):
    """Return sections in the deterministic order to compose."""

    def order(self, sections: Iterable[PromptSection]) -> tuple[PromptSection, ...]:
        """Return the ordered immutable section sequence."""

        ...


class DeclaredSectionOrder:
    """Preserve the caller's declared section order."""

    def order(self, sections: Iterable[PromptSection]) -> tuple[PromptSection, ...]:
        """Return sections unchanged as a tuple."""

        return tuple(sections)


__all__ = ["DeclaredSectionOrder", "PromptSectionOrder"]
