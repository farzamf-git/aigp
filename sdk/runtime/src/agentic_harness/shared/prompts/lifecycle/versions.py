"""Immutable lifecycle state for a published prompt version."""

from __future__ import annotations

from enum import StrEnum

from agentic_harness.shared.contracts import ImmutableSchema, SafeReference
from agentic_harness.shared.prompts.artifacts.references import PromptReference


class PromptVersionState(StrEnum):
    """Portable lifecycle states; hosts own persistence and transitions."""

    DRAFT = "draft"
    PUBLISHED = "published"
    ACTIVE = "active"
    SUPERSEDED = "superseded"


class PromptVersionRecord(ImmutableSchema):
    """Content-free lifecycle record for one immutable prompt reference."""

    prompt: PromptReference
    state: PromptVersionState
    references: tuple[SafeReference, ...] = ()


__all__ = ["PromptVersionRecord", "PromptVersionState"]
