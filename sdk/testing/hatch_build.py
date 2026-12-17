"""Package canonical AIGP certification manifests as Testing SDK resources."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class CustomBuildHook(BuildHookInterface):
    """Include canonical manifest bytes without maintaining generated copies."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        project_root = Path(self.root)
        repository_root = project_root.parents[1]
        source_manifests = tuple(
            sorted(repository_root.glob("blueprints/*/*/certification/manifest.json"))
        )
        packaged_root = project_root / "src" / "agentic_harness_testing" / "_resources" / "catalog"
        if source_manifests:
            resources = tuple((path, _capability_name(path)) for path in source_manifests)
        else:
            resources = tuple((path, path.stem) for path in sorted(packaged_root.glob("*.json")))
        if not resources:
            raise RuntimeError("canonical AIGP certification manifests are unavailable")
        capabilities = tuple(capability for _, capability in resources)
        if len(capabilities) != len(set(capabilities)):
            raise RuntimeError("canonical AIGP certification capabilities must be unique")

        destination_root = (
            "src/agentic_harness_testing/_resources/catalog"
            if self.target_name == "sdist"
            else "agentic_harness_testing/_resources/catalog"
        )
        for source, capability in resources:
            build_data["force_include"][str(source)] = f"{destination_root}/{capability}.json"

        public_api = repository_root / "blueprints" / "release" / "public-api-v1.json"
        if not public_api.is_file():
            public_api = (
                project_root
                / "src"
                / "agentic_harness_testing"
                / "_resources"
                / "public-api-v1.json"
            )
        if not public_api.is_file():
            raise RuntimeError("reviewed AIGP public API baseline is unavailable")
        public_api_destination = (
            "src/agentic_harness_testing/_resources/public-api-v1.json"
            if self.target_name == "sdist"
            else "agentic_harness_testing/_resources/public-api-v1.json"
        )
        build_data["force_include"][str(public_api)] = public_api_destination


def _capability_name(path: Path) -> str:
    document = json.loads(path.read_text(encoding="utf-8"))
    capability = document.get("capability")
    if not isinstance(capability, str) or not capability:
        raise RuntimeError(f"manifest {path} has no valid capability name")
    return capability
