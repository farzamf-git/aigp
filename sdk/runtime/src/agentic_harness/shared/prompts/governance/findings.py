"""Bounded, content-free prompt governance results."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema


class PromptFinding(ImmutableSchema):
    """A library-owned finding code without prompt-derived content."""

    code: Literal[
        "total_token_budget_exceeded",
        "section_token_budget_exceeded",
        "negative_directive_budget_exceeded",
        "repeated_instruction_budget_exceeded",
        "conflicting_instruction_budget_exceeded",
    ]
    severity: Literal["error"] = "error"
    occurrence_count: int = Field(ge=1)
    section: str | None = Field(default=None, max_length=64)


class PromptSectionAnalysis(ImmutableSchema):
    """Content-free budget result for one prompt section."""

    section: str = Field(max_length=64)
    estimated_tokens: int = Field(ge=0)
    token_budget: int | None = Field(default=None, ge=0)
    within_budget: bool = True


class PromptAnalysis(ImmutableSchema):
    """Aggregate prompt measurements safe to retain or publish."""

    estimated_tokens: int = Field(ge=0)
    negative_directive_count: int = Field(ge=0)
    repeated_instruction_count: int = Field(ge=0)
    conflicting_instruction_count: int = Field(ge=0)
    sections: tuple[PromptSectionAnalysis, ...] = ()
    findings: tuple[PromptFinding, ...] = ()
    findings_truncated: bool = False
    compliant: bool = True


__all__ = ["PromptAnalysis", "PromptFinding", "PromptSectionAnalysis"]
