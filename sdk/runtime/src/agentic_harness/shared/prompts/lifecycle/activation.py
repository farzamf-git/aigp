"""Active-version authority port owned by the host application."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.shared.prompts.lifecycle.versions import PromptVersionRecord


@runtime_checkable
class PromptActivationStore(Protocol):
    """Read and atomically change the active prompt version."""

    def active_version(self, name: str) -> str | None:
        """Return the current active version, if any."""

        ...

    def activate(self, name: str, version: str) -> PromptVersionRecord:
        """Atomically activate a previously published version."""

        ...


__all__ = ["PromptActivationStore"]
