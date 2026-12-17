"""Reusable policy models for deterministic prompt governance."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.prompts.artifacts.sections import PromptSection
from agentic_harness.shared.prompts.governance.findings import PromptAnalysis


class PromptPolicy(ImmutableSchema):
    """Deterministic token and instruction-quality limits."""

    max_total_tokens: int | None = Field(default=None, ge=0)
    max_section_tokens: int | None = Field(default=None, ge=0)
    section_token_budgets: dict[str, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)
    max_negative_directives: int | None = Field(default=None, ge=0)
    max_repeated_instructions: int = Field(default=0, ge=0)
    max_conflicting_instructions: int = Field(default=0, ge=0)
    max_findings: int = Field(default=20, ge=1, le=100)

    def analyze(
        self,
        text: str,
        *,
        sections: Iterable[PromptSection] = (),
    ) -> PromptAnalysis:
        """Analyze text without retaining or returning its content."""

        from agentic_harness.shared.prompts.governance.analyzer import analyze_prompt

        return analyze_prompt(text, policy=self, sections=sections)

    def enforce(
        self,
        text: str,
        *,
        sections: Iterable[PromptSection] = (),
    ) -> PromptAnalysis:
        """Return a compliant analysis or raise a content-free violation."""

        from agentic_harness.shared.prompts.governance.enforcement import PromptPolicyViolation

        analysis = self.analyze(text, sections=sections)
        if not analysis.compliant:
            raise PromptPolicyViolation(analysis)
        return analysis


__all__ = ["PromptPolicy"]
