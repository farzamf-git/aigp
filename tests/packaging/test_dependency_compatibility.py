"""Coordinated provider dependency compatibility for AIGP consumers."""

from __future__ import annotations

import shutil
import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

from agentic_harness_testing.publication.versioning import (
    check_rendered_release_metadata,
    render_release_metadata,
)

ROOT = Path(__file__).resolve().parents[2]


def _toml(relative_path: str) -> dict[str, object]:
    return tomllib.loads((ROOT / relative_path).read_text(encoding="utf-8"))


def test_dependency_compatibility_matches_release_and_package_pins() -> None:
    compatibility = _toml("blueprints/release/dependency-compatibility.toml")
    release = _toml("blueprints/release/version.toml")
    runtime = _toml("sdk/runtime/pyproject.toml")["project"]
    delivery = _toml("sdk/delivery/pyproject.toml")["project"]
    testing = _toml("sdk/testing/pyproject.toml")["project"]

    pins = compatibility["pins"]
    harness_release = release["version"]
    pydantic_pin = f"pydantic=={pins['pydantic']}"
    agentcore_pin = f"bedrock-agentcore=={pins['bedrock_agentcore']}"

    assert compatibility["harness_release"] == harness_release
    assert runtime["version"] == delivery["version"] == testing["version"] == harness_release
    assert pydantic_pin in runtime["dependencies"]
    assert pydantic_pin in delivery["dependencies"]
    assert pydantic_pin in testing["dependencies"]
    assert agentcore_pin in runtime["optional-dependencies"]["agentcore"]
    assert agentcore_pin in runtime["optional-dependencies"]["full"]


def test_resolved_environment_uses_certified_provider_versions() -> None:
    pins = _toml("blueprints/release/dependency-compatibility.toml")["pins"]

    assert version("pydantic") == pins["pydantic"]
    assert version("bedrock-agentcore") == pins["bedrock_agentcore"]


def test_version_renderer_rejects_and_repairs_stale_compatibility(tmp_path: Path) -> None:
    for relative in ("blueprints/release", "sdk/runtime", "sdk/delivery", "sdk/testing"):
        shutil.copytree(ROOT / relative, tmp_path / relative)
    shutil.copy2(ROOT / "uv.lock", tmp_path / "uv.lock")
    path = tmp_path / "blueprints/release/dependency-compatibility.toml"
    original = tomllib.loads(path.read_text())
    release = original["harness_release"]
    path.write_text(path.read_text().replace(f'harness_release = "{release}"',
                                            'harness_release = "0.0.0"'))

    with pytest.raises(RuntimeError, match="dependency-compatibility.toml"):
        check_rendered_release_metadata(tmp_path)
    assert render_release_metadata(tmp_path) == (path,)
    repaired = tomllib.loads(path.read_text())
    assert repaired["harness_release"] == release
    assert repaired["pins"] == original["pins"]
    check_rendered_release_metadata(tmp_path)
