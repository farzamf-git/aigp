"""Prompt-store test doubles."""

from __future__ import annotations

from agentic_harness.shared.prompts.stores.protocol import PromptStoreError


class FailingPromptStore:
    """Store double that deterministically raises ``PromptStoreError``."""

    def __init__(self, reason: str = "prompt store unavailable") -> None:
        self._reason = reason

    def read(self, rel_path: str) -> tuple[str, str]:
        """Raise a normalized store error."""

        raise PromptStoreError(f"{self._reason}: {rel_path}")


__all__ = ["FailingPromptStore"]
