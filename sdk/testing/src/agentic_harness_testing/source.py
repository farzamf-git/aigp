"""Immutable source identity for local checkouts and gitless release artifacts."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

_GIT_REVISION = re.compile(r"^[0-9a-f]{40}$")
_SOURCE_MANIFEST = ".agentic-source.json"
_RELEASE_REVISION_ENV = "AGENTIC_RELEASE_SOURCE_REVISION"
_CODEBUILD_REVISION_ENV = "CODEBUILD_RESOLVED_SOURCE_VERSION"


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    """One immutable source revision and its local cleanliness assertion."""

    revision: str
    worktree_clean: bool


def resolve_source_identity(
    repository_root: Path,
    *,
    environ: Mapping[str, str] | None = None,
) -> SourceIdentity:
    """Resolve source identity without assuming that release artifacts contain Git.

    A real local checkout remains authoritative for worktree cleanliness. A
    gitless archive is considered clean only when its immutable revision is
    supplied by the source-publisher manifest or an explicit release
    environment variable. All available revision authorities must agree.
    """

    root = repository_root.resolve()
    values = os.environ if environ is None else environ
    candidates: list[tuple[str, str]] = []

    manifest_revision = _manifest_revision(root)
    if manifest_revision is not None:
        candidates.append((_SOURCE_MANIFEST, manifest_revision))

    release_revision = str(values.get(_RELEASE_REVISION_ENV, "")).strip()
    if release_revision:
        candidates.append(
            (
                _RELEASE_REVISION_ENV,
                _validated_revision(release_revision, source=_RELEASE_REVISION_ENV),
            )
        )

    codebuild_revision = str(values.get(_CODEBUILD_REVISION_ENV, "")).strip()
    if codebuild_revision and _GIT_REVISION.fullmatch(codebuild_revision.lower()):
        candidates.append(
            (
                _CODEBUILD_REVISION_ENV,
                _validated_revision(codebuild_revision, source=_CODEBUILD_REVISION_ENV),
            )
        )

    git_revision, worktree_clean = _git_identity(root)
    if git_revision is not None:
        candidates.append(("Git HEAD", git_revision))

    if not candidates:
        if codebuild_revision:
            raise RuntimeError(
                "CodeBuild resolved an S3 object version, but no immutable Git "
                f"revision was supplied by {_SOURCE_MANIFEST} or "
                f"{_RELEASE_REVISION_ENV}"
            )
        raise RuntimeError("cannot resolve an immutable source revision")

    expected = candidates[0][1]
    conflicts = [name for name, revision in candidates[1:] if revision != expected]
    if conflicts:
        supplied = ", ".join(name for name, _revision in candidates)
        raise RuntimeError(f"source revision inputs disagree: {supplied}")

    return SourceIdentity(
        revision=expected,
        worktree_clean=worktree_clean if git_revision is not None else True,
    )


def _validated_revision(value: object, *, source: str) -> str:
    revision = str(value or "").strip().lower()
    if not _GIT_REVISION.fullmatch(revision):
        raise RuntimeError(f"{source} must contain one immutable 40-character Git SHA")
    return revision


def _manifest_revision(repository_root: Path) -> str | None:
    path = repository_root / _SOURCE_MANIFEST
    if not path.is_file():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping) or raw.get("schema_version") != "1":
        raise RuntimeError(f"{_SOURCE_MANIFEST} has an unsupported schema")
    branch = raw.get("branch")
    if not isinstance(branch, str) or not branch.strip():
        raise RuntimeError(f"{_SOURCE_MANIFEST} has an invalid branch")
    return _validated_revision(raw.get("revision"), source=f"{_SOURCE_MANIFEST} revision")


def _git_identity(repository_root: Path) -> tuple[str | None, bool]:
    try:
        probe = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=repository_root,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, False
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        return None, False

    revision = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=repository_root,
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repository_root,
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
    ).stdout
    return _validated_revision(revision, source="Git HEAD"), not bool(status.strip())


__all__ = ["SourceIdentity", "resolve_source_identity"]
