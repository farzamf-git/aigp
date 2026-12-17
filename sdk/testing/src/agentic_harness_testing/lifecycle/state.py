"""Resume state stores for interrupted local certification runs."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Protocol

from agentic_harness_testing.contracts import ProbeResult, ResourceManifest


@dataclass(frozen=True, slots=True)
class ResumeSnapshot:
    """Immutable checkpoint bound to one run and exact plan digest."""

    run_id: str
    plan_digest: str
    results: tuple[ProbeResult, ...] = ()
    resources: ResourceManifest | None = None

    def __post_init__(self) -> None:
        if not self.run_id:
            raise ValueError("run_id is required")
        if len(self.plan_digest) != 64:
            raise ValueError("plan_digest must be a SHA-256 digest")
        probe_ids = tuple(result.probe_id for result in self.results)
        if len(probe_ids) != len(set(probe_ids)):
            raise ValueError("resume results must have unique probe ids")
        if self.resources is not None and self.resources.run_id != self.run_id:
            raise ValueError("resource manifest must belong to the checkpoint run")


class ResumeStore(Protocol):
    """Persistence boundary for resumable execution."""

    def load(self, run_id: str) -> ResumeSnapshot | None: ...

    def save(self, snapshot: ResumeSnapshot) -> None: ...


class InMemoryResumeStore:
    """Thread-safe non-durable resume state."""

    def __init__(self) -> None:
        self._snapshots: dict[str, ResumeSnapshot] = {}
        self._lock = Lock()

    def load(self, run_id: str) -> ResumeSnapshot | None:
        with self._lock:
            return self._snapshots.get(run_id)

    def save(self, snapshot: ResumeSnapshot) -> None:
        with self._lock:
            self._snapshots[snapshot.run_id] = snapshot


class FileResumeStore:
    """Atomic JSON resume state confined to a caller-selected directory."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def load(self, run_id: str) -> ResumeSnapshot | None:
        path = self._path(run_id)
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        resources_payload = payload.get("resources")
        return ResumeSnapshot(
            run_id=payload["run_id"],
            plan_digest=payload["plan_digest"],
            results=tuple(ProbeResult.model_validate(item) for item in payload["results"]),
            resources=(
                ResourceManifest.model_validate(resources_payload)
                if resources_payload is not None
                else None
            ),
        )

    def save(self, snapshot: ResumeSnapshot) -> None:
        path = self._path(snapshot.run_id)
        payload = {
            "run_id": snapshot.run_id,
            "plan_digest": snapshot.plan_digest,
            "results": [result.model_dump(mode="json") for result in snapshot.results],
            "resources": (
                snapshot.resources.model_dump(mode="json")
                if snapshot.resources is not None
                else None
            ),
        }
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{snapshot.run_id}.",
            suffix=".tmp",
            dir=self._root,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _path(self, run_id: str) -> Path:
        if not run_id or any(character not in _SAFE_FILE_CHARS for character in run_id):
            raise ValueError("run_id contains unsafe path characters")
        path = (self._root / f"{run_id}.json").resolve()
        if path.parent != self._root:
            raise ValueError("resume path escaped its configured root")
        return path


_SAFE_FILE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
