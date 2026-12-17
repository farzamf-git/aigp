"""Tests for deterministic capability-manifest loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentic_harness_testing.catalog import FileManifestLoader, ManifestDecodeError
from agentic_harness_testing.contracts import CapabilityManifest, ProbeDefinition


def _document(capability: str) -> dict[str, object]:
    return {
        "capability": capability,
        "owner": f"agentic-{capability}",
        "catalog_ref": capability,
        "fingerprint_paths": [f"blueprints/{capability}/**"],
        "probes": [
            {
                "probe_id": f"{capability}.local",
                "title": f"{capability} local",
                "owner": f"agentic-{capability}",
                "phase": "local",
                "runner_ref": f"agentic_{capability}.certification:local",
            }
        ],
    }


def test_loader_sorts_paths_and_manifests_deterministically(tmp_path: Path) -> None:
    z_path = tmp_path / "z.json"
    a_path = tmp_path / "a.json"
    z_path.write_text(json.dumps(_document("zeta")), encoding="utf-8")
    a_path.write_text(json.dumps(_document("alpha")), encoding="utf-8")

    catalog = FileManifestLoader().load([z_path, a_path])

    assert tuple(manifest.capability for manifest in catalog.manifests) == (
        "alpha",
        "zeta",
    )


def test_loader_accepts_an_injected_non_json_decoder(tmp_path: Path) -> None:
    path = tmp_path / "manifest.yaml"
    path.write_text("not parsed by the reusable loader", encoding="utf-8")
    seen: list[tuple[str, bytes]] = []

    def decode_yaml(source: Path, content: bytes) -> dict[str, object]:
        seen.append((source.name, content))
        return _document("cache")

    catalog = FileManifestLoader(decoders={"yaml": decode_yaml}).load([path])

    assert catalog.manifests[0].capability == "cache"
    assert seen == [("manifest.yaml", b"not parsed by the reusable loader")]


def test_loader_rejects_unknown_formats_without_guessing(tmp_path: Path) -> None:
    path = tmp_path / "manifest.yaml"
    path.write_text("capability: cache", encoding="utf-8")

    with pytest.raises(ManifestDecodeError, match="no decoder configured"):
        FileManifestLoader().load([path])


def test_load_manifests_accepts_immutable_contract_instances() -> None:
    manifest = CapabilityManifest(
        capability="contracts",
        owner="agentic-contracts",
        catalog_ref="contracts",
        fingerprint_paths=("blueprints/shared/contracts/**",),
        probes=(
            ProbeDefinition(
                probe_id="contracts.local",
                title="contracts local",
                owner="agentic-contracts",
                phase="local",
                runner_ref="agentic_harness.shared.contracts.certification:local",
            ),
        ),
    )

    catalog = FileManifestLoader().load_manifests([manifest])

    assert catalog.manifests == (manifest,)
