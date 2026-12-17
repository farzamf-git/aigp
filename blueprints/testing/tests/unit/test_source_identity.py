"""Source identity works for both local Git and immutable release archives."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agentic_harness_testing import resolve_source_identity


def test_gitless_source_uses_explicit_release_revision(tmp_path: Path) -> None:
    revision = "a" * 40

    identity = resolve_source_identity(
        tmp_path,
        environ={"AGENTIC_RELEASE_SOURCE_REVISION": revision},
    )

    assert identity.revision == revision
    assert identity.worktree_clean is True


def test_gitless_s3_source_uses_publisher_manifest(tmp_path: Path) -> None:
    revision = "b" * 40
    (tmp_path / ".agentic-source.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "revision": revision,
                "branch": "main",
            }
        ),
        encoding="utf-8",
    )

    identity = resolve_source_identity(
        tmp_path,
        environ={"CODEBUILD_RESOLVED_SOURCE_VERSION": "s3-object-version-id"},
    )

    assert identity.revision == revision
    assert identity.worktree_clean is True


def test_gitless_s3_source_without_revision_evidence_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="S3 object version"):
        resolve_source_identity(
            tmp_path,
            environ={"CODEBUILD_RESOLVED_SOURCE_VERSION": "s3-object-version-id"},
        )


def test_local_dirty_worktree_remains_dirty_with_matching_release_revision(
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    repository.mkdir()
    _git("init", cwd=repository)
    _git("config", "user.email", "test@example.com", cwd=repository)
    _git("config", "user.name", "Test User", cwd=repository)
    tracked = repository / "tracked.txt"
    tracked.write_text("committed\n", encoding="utf-8")
    _git("add", "tracked.txt", cwd=repository)
    _git("commit", "-m", "initial", cwd=repository)
    revision = _git("rev-parse", "HEAD", cwd=repository)
    tracked.write_text("dirty\n", encoding="utf-8")

    identity = resolve_source_identity(
        repository,
        environ={"AGENTIC_RELEASE_SOURCE_REVISION": revision},
    )

    assert identity.revision == revision
    assert identity.worktree_clean is False


def test_conflicting_gitless_revision_authorities_fail_closed(tmp_path: Path) -> None:
    (tmp_path / ".agentic-source.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "revision": "a" * 40,
                "branch": "main",
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="inputs disagree"):
        resolve_source_identity(
            tmp_path,
            environ={"AGENTIC_RELEASE_SOURCE_REVISION": "b" * 40},
        )


def _git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
