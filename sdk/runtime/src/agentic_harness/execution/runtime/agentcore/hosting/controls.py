"""Composable reserved control requests handled before business dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.shared.contracts.execution.ports import (
    RuntimeControlHandler,
    RuntimeControlMatcher,
)


@dataclass(frozen=True, slots=True)
class RuntimeControl:
    """One named, injected control request such as a health probe."""

    name: str
    matches: RuntimeControlMatcher
    handle: RuntimeControlHandler

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("runtime control name must not be empty")
