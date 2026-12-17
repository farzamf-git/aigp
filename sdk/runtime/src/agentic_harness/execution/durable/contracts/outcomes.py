"""Step execution and safe-reuse outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ReuseKind(StrEnum):
    NONE = "none"
    SKIP = "skip"
    CACHE = "cache"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class StepOutcome:
    """Reference-only outcome returned by an injected step runner."""

    output_ref: str | None = None
    output_digest: str | None = None
    target_ref: str = "target:unspecified"
    routing_decision_ref: str | None = None
    prompt_bundle_ref: str | None = None
    prompt_version: str | None = None
    prompt_digest: str | None = None


__all__ = ["ReuseKind", "StepOutcome"]
