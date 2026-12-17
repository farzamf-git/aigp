"""In-memory prompt store for tests and embedded consumers."""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness.shared.prompts.stores.protocol import PromptStoreError


class MemoryPromptStore:
    """Read immutable prompt artifacts from a copied mapping."""

    def __init__(self, artifacts: Mapping[str, str], *, source: str = "memory") -> None:
        self._artifacts = dict(artifacts)
        self._source = source

    def read(self, rel_path: str) -> tuple[str, str]:
        """Return one mapped prompt or raise :class:`PromptStoreError`."""

        try:
            text = self._artifacts[rel_path]
        except KeyError:
            raise PromptStoreError(f"memory prompt not found: {rel_path}") from None
        return text, f"{self._source}:{rel_path}"


__all__ = ["MemoryPromptStore"]
