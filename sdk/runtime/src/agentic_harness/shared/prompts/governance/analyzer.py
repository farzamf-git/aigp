"""Deterministic prompt analysis without model or tokenizer dependencies."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from typing import TYPE_CHECKING

from agentic_harness.shared.prompts.artifacts.sections import PromptSection
from agentic_harness.shared.prompts.governance.findings import (
    PromptAnalysis,
    PromptFinding,
    PromptSectionAnalysis,
)

if TYPE_CHECKING:
    from agentic_harness.shared.prompts.governance.policies import PromptPolicy

_INSTRUCTION_BOUNDARY = re.compile(r"(?:[\r\n]+|(?<=[.!?;])\s+)")
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s*")
_WHITESPACE = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)
_NEGATIVE_PREFIX = re.compile(
    r"^(?:(?:please\s+)?(?:you\s+)?)?"
    r"(?:do\s+not|don't|never|must\s+not|should\s+not|shall\s+not|"
    r"avoid|refrain\s+from|prohibit(?:ed)?(?:\s+from)?)\b\s*",
)
_COURTESY_PREFIX = re.compile(r"^(?:(?:please|always)\s+)+")
_POSITIVE_PREFIX = re.compile(
    r"^(?:(?:you\s+)?)?"
    r"(?:must|should|shall|need\s+to|do|ensure(?:\s+that)?|"
    r"make\s+sure(?:\s+that)?)\b\s*",
)
_SAFE_SECTION_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def estimate_tokens(text: str) -> int:
    """Return ``ceil(UTF-8 byte length / 4)`` as a stable estimate."""

    byte_count = len(text.encode("utf-8"))
    return (byte_count + 3) // 4


def analyze_prompt(
    text: str,
    *,
    policy: PromptPolicy | None = None,
    sections: Iterable[PromptSection] = (),
) -> PromptAnalysis:
    """Return bounded, content-free deterministic quality results."""

    if policy is None:
        from agentic_harness.shared.prompts.governance.policies import PromptPolicy

        policy = PromptPolicy()

    section_values = tuple(sections)
    section_results: list[PromptSectionAnalysis] = []
    candidate_findings: list[PromptFinding] = []

    total_tokens = estimate_tokens(text)
    if policy.max_total_tokens is not None and total_tokens > policy.max_total_tokens:
        candidate_findings.append(
            PromptFinding(
                code="total_token_budget_exceeded",
                occurrence_count=total_tokens - policy.max_total_tokens,
            )
        )

    for index, section in enumerate(section_values):
        safe_name = _safe_section_name(section.name, index)
        section_tokens = estimate_tokens(section.text)
        section_budget = policy.section_token_budgets.get(
            section.name,
            policy.max_section_tokens,
        )
        within_budget = section_budget is None or section_tokens <= section_budget
        section_results.append(
            PromptSectionAnalysis(
                section=safe_name,
                estimated_tokens=section_tokens,
                token_budget=section_budget,
                within_budget=within_budget,
            )
        )
        if not within_budget:
            candidate_findings.append(
                PromptFinding(
                    code="section_token_budget_exceeded",
                    occurrence_count=section_tokens - section_budget,
                    section=safe_name,
                )
            )

    negative_count, repeated_count, conflict_count = _instruction_counts(text)
    if (
        policy.max_negative_directives is not None
        and negative_count > policy.max_negative_directives
    ):
        candidate_findings.append(
            PromptFinding(
                code="negative_directive_budget_exceeded",
                occurrence_count=negative_count - policy.max_negative_directives,
            )
        )
    if repeated_count > policy.max_repeated_instructions:
        candidate_findings.append(
            PromptFinding(
                code="repeated_instruction_budget_exceeded",
                occurrence_count=repeated_count - policy.max_repeated_instructions,
            )
        )
    if conflict_count > policy.max_conflicting_instructions:
        candidate_findings.append(
            PromptFinding(
                code="conflicting_instruction_budget_exceeded",
                occurrence_count=conflict_count - policy.max_conflicting_instructions,
            )
        )

    findings = tuple(candidate_findings[: policy.max_findings])
    return PromptAnalysis(
        estimated_tokens=total_tokens,
        negative_directive_count=negative_count,
        repeated_instruction_count=repeated_count,
        conflicting_instruction_count=conflict_count,
        sections=tuple(section_results),
        findings=findings,
        findings_truncated=len(candidate_findings) > len(findings),
        compliant=not candidate_findings,
    )


def _instruction_counts(text: str) -> tuple[int, int, int]:
    normalized: list[tuple[bool, str]] = []
    for unit in _INSTRUCTION_BOUNDARY.split(text):
        value = _BULLET_PREFIX.sub("", unit.strip())
        if not value:
            continue
        negative_match = _NEGATIVE_PREFIX.match(value.casefold().replace("’", "'"))
        negative = negative_match is not None
        if negative_match is not None:
            value = value[negative_match.end() :]
        else:
            courtesy_match = _COURTESY_PREFIX.match(value.casefold())
            if courtesy_match is not None:
                value = value[courtesy_match.end() :]
            positive_match = _POSITIVE_PREFIX.match(value.casefold())
            if positive_match is not None:
                value = value[positive_match.end() :]
        core = _normalize_instruction(value)
        if core:
            normalized.append((negative, core))

    canonical = [f"not:{core}" if negative else core for negative, core in normalized]
    repeated_count = sum(count - 1 for count in Counter(canonical).values() if count > 1)
    positive = {core for negative, core in normalized if not negative}
    negative = {core for negative, core in normalized if negative}
    return (
        sum(1 for is_negative, _core in normalized if is_negative),
        repeated_count,
        len(positive & negative),
    )


def _normalize_instruction(value: str) -> str:
    normalized = _NON_WORD.sub(" ", value.casefold())
    return _WHITESPACE.sub(" ", normalized).strip()


def _safe_section_name(name: str, index: int) -> str:
    if _SAFE_SECTION_NAME.fullmatch(name):
        return name
    return f"section-{index}"


__all__ = ["analyze_prompt", "estimate_tokens"]
