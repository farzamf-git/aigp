"""Rollback orchestration port for host-owned active-version state."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.lifecycle.versions import PromptVersionRecord


@runtime_checkable
class PromptRollbackManager(Protocol):
    """Restore a previously published prompt version."""

    def rollback(self, name: str, version: str) -> PromptVersionRecord:
        """Activate the requested retained version and return its record."""

        ...


__all__ = ["PromptRollbackManager"]
