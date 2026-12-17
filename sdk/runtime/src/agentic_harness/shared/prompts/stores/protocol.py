"""Provider-neutral prompt storage contract."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class PromptStoreError(Exception):
    """A prompt backend could not read the requested immutable artifact."""


@runtime_checkable
class PromptStore(Protocol):
    """Read prompt text by relative artifact path."""

    def read(self, rel_path: str) -> tuple[str, str]:
        """Return ``(text, source)`` or raise :class:`PromptStoreError`."""

        ...


__all__ = ["PromptStore", "PromptStoreError"]
