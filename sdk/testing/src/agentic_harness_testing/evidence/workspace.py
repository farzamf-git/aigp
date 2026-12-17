"""Confined, deterministic artifact paths for certification evidence."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


class EvidenceWorkspace:
    """Own all files produced by one certification run.

    Paths are repository-independent, created before use, and may never escape
    the configured run root. Atomic writes prevent interrupted probes from
    publishing partial evidence as a successful artifact.
    """

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def directory(self, *parts: str) -> Path:
        """Return an existing directory confined to the workspace."""

        path = self._resolve(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def path(self, *parts: str, create_parent: bool = True) -> Path:
        """Return a confined file path, creating its parent when requested."""

        path = self._resolve(*parts)
        if create_parent:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write_text(self, relative_path: str, value: str) -> Path:
        """Atomically write UTF-8 evidence."""

        path = self.path(relative_path)
        self._atomic_write(path, value)
        return path

    def write_json(self, relative_path: str, value: Any) -> Path:
        """Atomically write canonical human-readable JSON evidence."""

        return self.write_text(
            relative_path,
            json.dumps(value, indent=2, sort_keys=True, default=str) + "\n",
        )

    def relative(self, path: Path) -> str:
        """Return a portable workspace-relative reference."""

        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise ValueError("evidence path is outside the configured workspace")
        return resolved.relative_to(self.root).as_posix()

    def _resolve(self, *parts: str) -> Path:
        if not parts or any(not part for part in parts):
            raise ValueError("evidence path requires non-empty components")
        path = self.root.joinpath(*parts).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("evidence path escaped or targeted the workspace root")
        return path

    @staticmethod
    def _atomic_write(path: Path, value: str) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(value)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


__all__ = ["EvidenceWorkspace"]
