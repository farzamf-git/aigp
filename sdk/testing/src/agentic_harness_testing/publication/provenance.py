"""Immutable repository provenance for signed AIGP release candidates."""

from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

_GIT_REVISION = re.compile(r"^[0-9a-f]{40}$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$")


@dataclass(frozen=True, slots=True)
class RepositoryProvenance:
    """One clean Git repository state admitted into release evidence."""

    repository: str
    revision: str
    clean: bool = True


def resolve_repository_provenance(repository_root: Path) -> RepositoryProvenance:
    """Return exact clean-tree provenance or fail before artifact signing."""

    root = repository_root.resolve()
    topology_path = root / "blueprints/release/package-topology.toml"
    try:
        topology = tomllib.loads(topology_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise RuntimeError("canonical package topology is unavailable") from error
    repository_config = topology.get("repository")
    repository = (
        str(repository_config.get("name") or "")
        if isinstance(repository_config, dict)
        else ""
    )
    if _REPOSITORY.fullmatch(repository) is None:
        raise RuntimeError("canonical package topology has an invalid repository identity")

    status = subprocess.run(
        ("git", "status", "--porcelain=v1", "--untracked-files=all"),
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    if status.stdout.strip():
        raise RuntimeError("release candidates require a clean Git working tree")
    revision = subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if _GIT_REVISION.fullmatch(revision) is None:
        raise RuntimeError("release candidate Git revision is invalid")
    return RepositoryProvenance(repository=repository, revision=revision)


__all__ = ["RepositoryProvenance", "resolve_repository_provenance"]
