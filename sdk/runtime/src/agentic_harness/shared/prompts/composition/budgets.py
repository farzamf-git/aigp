"""Structural budget policy consumed during prompt composition."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.artifacts.sections import PromptSection
from agentic_harness.shared.prompts.governance.findings import PromptAnalysis


@runtime_checkable
class PromptBudgetPolicy(Protocol):
    """Enforce deterministic limits over composed prompt content."""

    def enforce(
        self,
        text: str,
        *,
        sections: Iterable[PromptSection] = (),
    ) -> PromptAnalysis:
        """Return analysis or raise a policy-specific exception."""

        ...


__all__ = ["PromptBudgetPolicy"]
