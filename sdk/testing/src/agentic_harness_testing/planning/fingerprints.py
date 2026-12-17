"""Stable content fingerprints for deterministic certification plans."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel


def stable_fingerprint(value: Any) -> str:
    """Hash a JSON-compatible value using canonical ordering and encoding."""

    normalized = _normalize(value)
    payload = json.dumps(
        normalized,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def fingerprint_files(
    root: Path,
    patterns: Sequence[str],
) -> str:
    """Hash paths and bytes matched by safe repository-relative glob patterns."""

    resolved_root = root.resolve()
    matched: dict[str, str] = {}
    for pattern in sorted(set(patterns)):
        candidate_pattern = Path(pattern)
        if candidate_pattern.is_absolute() or ".." in candidate_pattern.parts:
            raise ValueError(f"unsafe fingerprint pattern: {pattern!r}")
        candidates: set[Path] = set()
        for path in resolved_root.glob(pattern):
            if path.is_dir():
                candidates.update(item for item in path.rglob("*") if item.is_file())
            elif path.is_file():
                candidates.add(path)
        for path in sorted(candidates, key=lambda item: item.as_posix()):
            if not path.is_file():
                continue
            resolved = path.resolve()
            try:
                relative = resolved.relative_to(resolved_root).as_posix()
            except ValueError as error:
                raise ValueError(f"fingerprint path escapes root: {path}") from error
            matched[relative] = hashlib.sha256(resolved.read_bytes()).hexdigest()
    return stable_fingerprint(matched)


def _normalize(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _normalize(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        return {
            str(key): _normalize(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_normalize(item) for item in value), key=_stable_sort_key)
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, bytes):
        return {"sha256": hashlib.sha256(value).hexdigest()}
    return value


def _stable_sort_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
