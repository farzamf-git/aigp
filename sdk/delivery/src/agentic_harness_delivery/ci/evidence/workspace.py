"""Confined artifact workspace for one governed CI release."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class ReleaseEvidenceWorkspace:
    """Create and atomically write evidence only below one release root."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def directory(self, *parts: str) -> Path:
        path = self._resolve(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def path(self, *parts: str) -> Path:
        path = self._resolve(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def write_json(self, relative_path: str, payload: Any) -> Path:
        path = self.path(relative_path)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True, default=str)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    @contextmanager
    def staged_file(self, relative_path: str) -> Iterator[tuple[Path, Path]]:
        """Stage externally produced evidence and publish it atomically."""

        path = self.path(relative_path)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".staging",
            dir=path.parent,
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        temporary.unlink()
        try:
            yield temporary, path
            if not temporary.is_file():
                raise RuntimeError(f"external evidence producer did not create {relative_path}")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _resolve(self, *parts: str) -> Path:
        if not parts or any(not part for part in parts):
            raise ValueError("release evidence path requires non-empty components")
        path = self.root.joinpath(*parts).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("release evidence path escaped or targeted the workspace root")
        return path


__all__ = ["ReleaseEvidenceWorkspace"]
