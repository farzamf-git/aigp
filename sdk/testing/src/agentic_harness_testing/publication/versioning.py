"""Canonical AIGP release-version loading and derived-file rendering."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

_PROJECT_VERSION = re.compile(r'(?m)^(version = ")[^"]+(")$')
_COMPATIBILITY_RELEASE = re.compile(r'(?m)^(harness_release = ")[^"]+(")$')
_INTERNAL_PIN = re.compile(r'(aigp-agentic-harness(?:-delivery)?==)[^"]+')
_DISTRIBUTIONS = {
    "aigp-agentic-harness": "sdk/runtime",
    "aigp-agentic-harness-delivery": "sdk/delivery",
    "aigp-agentic-harness-testing": "sdk/testing",
}


@dataclass(frozen=True, slots=True)
class ReleaseVersion:
    """Validated release version loaded from the canonical source."""

    value: str
    source: Path


def load_release_version(repository_root: Path) -> ReleaseVersion:
    """Load the one authoritative version for all AIGP distributions."""

    source = repository_root / "blueprints/release/version.toml"
    raw = tomllib.loads(source.read_text(encoding="utf-8"))
    if raw.get("schema_version") != "1":
        raise RuntimeError("unsupported AIGP release-version schema")
    value = str(raw.get("version", "")).strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[a-zA-Z0-9.+-]*)?", value):
        raise RuntimeError(f"invalid AIGP release version: {value!r}")
    return ReleaseVersion(value=value, source=source)


def _render_pyproject(content: str, version: str) -> str:
    rendered, count = _PROJECT_VERSION.subn(rf"\g<1>{version}\g<2>", content, count=1)
    if count != 1:
        raise RuntimeError("project metadata must contain exactly one static version")
    return _INTERNAL_PIN.sub(rf"\g<1>{version}", rendered)


def _version_module(version: str) -> str:
    return (
        '"""Generated from ``blueprints/release/version.toml``; do not edit directly."""\n\n'
        f'__version__ = "{version}"\n'
    )


def _derived_files(repository_root: Path) -> dict[Path, str]:
    release = load_release_version(repository_root)
    projects = {
        "runtime": "agentic_harness",
        "delivery": "agentic_harness_delivery",
        "testing": "agentic_harness_testing",
    }
    rendered: dict[Path, str] = {}
    compatibility_file = repository_root / "blueprints/release/dependency-compatibility.toml"
    compatibility, count = _COMPATIBILITY_RELEASE.subn(
        rf"\g<1>{release.value}\g<2>",
        compatibility_file.read_text(encoding="utf-8"),
    )
    if count != 1:
        raise RuntimeError("dependency compatibility must contain exactly one AIGP release")
    rendered[compatibility_file] = compatibility
    for project, import_root in projects.items():
        project_file = repository_root / f"sdk/{project}/pyproject.toml"
        rendered[project_file] = _render_pyproject(
            project_file.read_text(encoding="utf-8"),
            release.value,
        )
        rendered[repository_root / f"sdk/{project}/src/{import_root}/_version.py"] = (
            _version_module(release.value)
        )
    return rendered


def render_release_metadata(repository_root: Path) -> tuple[Path, ...]:
    """Render every version-bearing package file from the canonical source."""

    changed: list[Path] = []
    for path, expected in _derived_files(repository_root).items():
        actual = path.read_text(encoding="utf-8") if path.is_file() else ""
        if actual != expected:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(expected, encoding="utf-8")
            changed.append(path)
    return tuple(changed)


def check_rendered_release_metadata(repository_root: Path) -> None:
    """Fail when package metadata is stale relative to the version source."""

    release = load_release_version(repository_root)
    stale = [
        path.relative_to(repository_root).as_posix()
        for path, expected in _derived_files(repository_root).items()
        if not path.is_file() or path.read_text(encoding="utf-8") != expected
    ]
    if stale:
        raise RuntimeError(
            "AIGP release metadata is stale; run render_release_metadata: " + ", ".join(stale)
        )
    lock_path = repository_root / "uv.lock"
    lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    packages = lock.get("package")
    if not isinstance(packages, list):
        raise RuntimeError("AIGP workspace lock does not contain package records")
    stale_lock: list[str] = []
    for distribution, editable_path in _DISTRIBUTIONS.items():
        records = [
            record
            for record in packages
            if isinstance(record, dict) and record.get("name") == distribution
        ]
        if len(records) != 1:
            stale_lock.append(f"{distribution}: expected one workspace record")
            continue
        record = records[0]
        if record.get("version") != release.value:
            stale_lock.append(
                f"{distribution}: lock has {record.get('version')!r}, expected {release.value!r}"
            )
        if record.get("source") != {"editable": editable_path}:
            stale_lock.append(
                f"{distribution}: lock source must be editable {editable_path!r}"
            )
    if stale_lock:
        raise RuntimeError(
            "AIGP workspace lock is stale; run uv lock: " + "; ".join(stale_lock)
        )


__all__ = [
    "ReleaseVersion",
    "check_rendered_release_metadata",
    "load_release_version",
    "render_release_metadata",
]
