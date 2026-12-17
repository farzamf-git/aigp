"""Deterministic, privacy-safe inputs for governed OCI release builds."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path

_DIGEST_PIN = re.compile(r"@sha256:[0-9a-f]{64}$")
_FROM = re.compile(
    r"^\s*FROM(?:\s+--platform=\S+)?\s+(?P<image>\S+)"
    r"(?:\s+AS\s+(?P<stage>[A-Za-z0-9_.-]+))?\s*$",
    re.IGNORECASE,
)
_COPY_FROM = re.compile(r"^\s*COPY\s+--from=(?P<source>\S+)", re.IGNORECASE)


@dataclass(frozen=True)
class OciBuildProvenance:
    """Content bindings retained with one runtime image descriptor."""

    schema_version: str
    source_revision: str
    build_ref: str
    platform: str
    dockerfile: str
    dockerfile_sha256: str
    lockfile_sha256: str
    base_images: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a deterministic JSON-compatible representation."""

        return asdict(self)


def sha256_file(path: Path) -> str:
    """Hash one build input without loading it into memory."""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def opaque_build_ref(build_identity: str) -> str:
    """Return a non-reversible reference for one CodeBuild execution."""

    identity = build_identity.strip()
    if not identity:
        raise RuntimeError("OCI publication requires a unique build identity")
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def pinned_base_images(dockerfile: Path) -> tuple[str, ...]:
    """Return every external image reference or fail on an unpinned base."""

    stages: set[str] = set()
    images: list[str] = []
    for raw_line in dockerfile.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        from_match = _FROM.match(line)
        if from_match:
            image = from_match.group("image")
            if not _DIGEST_PIN.search(image):
                raise RuntimeError(
                    f"OCI Dockerfile base image must use a complete sha256 digest: {image}"
                )
            images.append(image)
            stage = from_match.group("stage")
            if stage:
                stages.add(stage)
            continue
        copy_match = _COPY_FROM.match(line)
        if copy_match:
            source = copy_match.group("source")
            if source in stages or source.isdigit():
                continue
            if not _DIGEST_PIN.search(source):
                raise RuntimeError(
                    f"OCI Dockerfile external COPY source must use a complete sha256 digest: "
                    f"{source}"
                )
            images.append(source)
    if not images:
        raise RuntimeError(f"OCI Dockerfile has no pinned external image: {dockerfile}")
    return tuple(images)


def describe_build_inputs(
    *,
    repository_root: Path,
    dockerfile: str,
    platform: str,
    source_revision: str,
    build_identity: str,
) -> OciBuildProvenance:
    """Bind source, execution, lockfile, Dockerfile, platform, and base images."""

    dockerfile_path = (repository_root / dockerfile).resolve()
    root = repository_root.resolve()
    if not dockerfile_path.is_relative_to(root) or not dockerfile_path.is_file():
        raise RuntimeError(f"OCI Dockerfile is unavailable: {dockerfile}")
    lockfile = root / "uv.lock"
    if not lockfile.is_file():
        raise RuntimeError("OCI publication requires the locked dependency graph")
    return OciBuildProvenance(
        schema_version="1",
        source_revision=source_revision,
        build_ref=opaque_build_ref(build_identity),
        platform=platform,
        dockerfile=dockerfile_path.relative_to(root).as_posix(),
        dockerfile_sha256=sha256_file(dockerfile_path),
        lockfile_sha256=sha256_file(lockfile),
        base_images=pinned_base_images(dockerfile_path),
    )


__all__ = [
    "OciBuildProvenance",
    "describe_build_inputs",
    "opaque_build_ref",
    "pinned_base_images",
    "sha256_file",
]
