"""Filesystem-backed prompt artifacts for local use and fallback."""

from __future__ import annotations

from pathlib import Path

from agentic_harness.shared.prompts.stores.protocol import PromptStoreError


class LocalPromptStore:
    """Read immutable prompt files beneath a configured base directory."""

    def __init__(self, base_dir: Path | str) -> None:
        self._base_dir = Path(base_dir)

    @property
    def base_dir(self) -> Path:
        """Return the configured prompt root."""

        return self._base_dir

    def read(self, rel_path: str) -> tuple[str, str]:
        """Read and classify one local prompt artifact."""

        path = self._base_dir / rel_path
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise PromptStoreError(f"local prompt read failed for {path}: {exc}") from exc
        try:
            shown = path.relative_to(self._base_dir)
        except ValueError:
            shown = path
        return text, f"local:{shown}"


__all__ = ["LocalPromptStore"]
