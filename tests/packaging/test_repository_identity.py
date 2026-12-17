"""Independent repository identity and release-provenance checks."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from agentic_harness_testing.publication.provenance import (
    resolve_repository_provenance,
)


def _git(root: Path, *arguments: str) -> str:
    environment = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Repository Identity Test",
        "GIT_AUTHOR_EMAIL": "repository@example.invalid",
        "GIT_COMMITTER_NAME": "Repository Identity Test",
        "GIT_COMMITTER_EMAIL": "repository@example.invalid",
    }
    result = subprocess.run(
        ("git", *arguments),
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _repository(tmp_path: Path, *, repository_name: str = "agentic-harness") -> Path:
    root = tmp_path / "repository"
    topology = root / "blueprints/release/package-topology.toml"
    topology.parent.mkdir(parents=True)
    topology.write_text(
        f'[repository]\nname = "{repository_name}"\n',
        encoding="utf-8",
    )
    _git(root, "init", "-b", "main")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "initialize independent product repository")
    return root


def test_clean_repository_uses_canonical_topology_identity(tmp_path: Path) -> None:
    root = _repository(tmp_path)

    provenance = resolve_repository_provenance(root)

    assert provenance.repository == "agentic-harness"
    assert provenance.revision == _git(root, "rev-parse", "HEAD")
    assert provenance.clean is True


def test_missing_or_invalid_repository_identity_fails_closed(tmp_path: Path) -> None:
    root = _repository(tmp_path, repository_name="!")

    with pytest.raises(RuntimeError, match="invalid repository identity"):
        resolve_repository_provenance(root)

    (root / "blueprints/release/package-topology.toml").unlink()
    with pytest.raises(RuntimeError, match="package topology is unavailable"):
        resolve_repository_provenance(root)


def test_dirty_repository_cannot_become_a_release_candidate(tmp_path: Path) -> None:
    root = _repository(tmp_path)
    (root / "uncommitted.txt").write_text("change\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="clean Git working tree"):
        resolve_repository_provenance(root)
