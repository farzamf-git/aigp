"""Conditional commit outcome."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ConditionalCommit:
    committed: bool
    reason: str | None = None


__all__ = ["ConditionalCommit"]
