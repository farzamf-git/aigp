"""Deterministic fingerprints for every input that can change a distribution."""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass
from pathlib import Path

_EXCLUDED_PARTS = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
    }
)
_EXCLUDED_SUFFIXES = frozenset({".pyc", ".pyo"})


@dataclass(frozen=True, slots=True)
class DistributionSourceFingerprint:
    """One distribution's canonical, path-aware source digest."""

    distribution: str
    sha256: str


def _source_files(repository_root: Path, patterns: tuple[str, ...]) -> tuple[Path, ...]:
    files: set[Path] = set()
    for pattern in patterns:
        matches = tuple(repository_root.glob(pattern))
        if not matches:
            raise RuntimeError(f"release source input matched no files: {pattern}")
        for match in matches:
            candidates = match.rglob("*") if match.is_dir() else (match,)
            for candidate in candidates:
                relative = candidate.relative_to(repository_root)
                if (
                    candidate.is_file()
                    and not (_EXCLUDED_PARTS & set(relative.parts))
                    and candidate.suffix not in _EXCLUDED_SUFFIXES
                ):
                    files.add(candidate)
    if not files:
        raise RuntimeError("release source inventory is empty")
    return tuple(sorted(files, key=lambda path: path.relative_to(repository_root).as_posix()))


def _fingerprint(repository_root: Path, files: tuple[Path, ...]) -> str:
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(repository_root).as_posix().encode("utf-8")
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def distribution_source_fingerprints(
    repository_root: Path,
) -> tuple[DistributionSourceFingerprint, ...]:
    """Fingerprint the explicit source inventory for all coordinated packages."""

    repository_root = repository_root.resolve()
    topology = tomllib.loads(
        (repository_root / "blueprints/release/package-topology.toml").read_text(
            encoding="utf-8"
        )
    )
    prefix = str(topology["distribution_prefix"])
    results: list[DistributionSourceFingerprint] = []
    for key in ("runtime", "delivery", "testing"):
        definition = topology["distributions"][key]
        patterns = tuple(str(item) for item in definition.get("source_inputs", ()))
        if not patterns:
            raise RuntimeError(f"{key} release topology has no source_inputs")
        distribution = str(definition["name_template"]).format(
            distribution_prefix=prefix
        )
        results.append(
            DistributionSourceFingerprint(
                distribution=distribution,
                sha256=_fingerprint(
                    repository_root,
                    _source_files(repository_root, patterns),
                ),
            )
        )
    return tuple(results)


__all__ = [
    "DistributionSourceFingerprint",
    "distribution_source_fingerprints",
]
