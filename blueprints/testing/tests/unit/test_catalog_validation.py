"""Tests for cross-manifest catalog invariants."""

from __future__ import annotations

import pytest

from agentic_harness_testing.catalog import (
    CatalogValidationError,
    FileManifestLoader,
    ManifestDecodeError,
)


def _document(
    capability: str,
    *,
    probe_id: str | None = None,
    dependencies: tuple[str, ...] = (),
    fingerprint_paths: tuple[str, ...] | None = None,
) -> dict[str, object]:
    return {
        "capability": capability,
        "owner": f"agentic-{capability}",
        "catalog_ref": capability,
        "fingerprint_paths": list(fingerprint_paths or (f"blueprints/{capability}/**",)),
        "probes": [
            {
                "probe_id": probe_id or f"{capability}.local",
                "title": f"{capability} local",
                "owner": f"agentic-{capability}",
                "phase": "local",
                "dependencies": list(dependencies),
                "runner_ref": f"agentic_{capability}.certification:local",
            }
        ],
    }


def test_catalog_rejects_probe_ids_duplicated_across_capabilities() -> None:
    documents = [
        _document("contracts", probe_id="shared.local"),
        _document("config", probe_id="shared.local"),
    ]

    with pytest.raises(CatalogValidationError, match="registered by both"):
        FileManifestLoader().load_documents(documents)


def test_catalog_rejects_an_empty_manifest_set() -> None:
    with pytest.raises(CatalogValidationError, match="cannot be empty"):
        FileManifestLoader().load_documents([])


def test_catalog_rejects_unknown_probe_dependencies() -> None:
    document = _document("cache", dependencies=("identity.missing",))

    with pytest.raises(CatalogValidationError, match="unknown dependencies"):
        FileManifestLoader().load_documents([document])


def test_catalog_rejects_unsafe_fingerprint_paths() -> None:
    document = _document("cache", fingerprint_paths=("../consumer/**",))

    with pytest.raises(CatalogValidationError, match="unsafe fingerprint path"):
        FileManifestLoader().load_documents([document])


def test_catalog_ref_can_be_resolved_by_an_injected_canonical_catalog() -> None:
    document = _document("agentcore-runtime")
    document["catalog_ref"] = "runtime"
    loader = FileManifestLoader(catalog_owners={"runtime": "agentcore-runtime"})

    catalog = loader.load_documents([document])

    assert catalog.manifests[0].catalog_ref == "runtime"


def test_catalog_rejects_malformed_documents_with_source_context() -> None:
    document = _document("cache")
    document["unexpected"] = True

    with pytest.raises(ManifestDecodeError, match=r"document\[0\]"):
        FileManifestLoader().load_documents([document])


def test_integration_edges_are_consumer_owned_and_reference_known_probes() -> None:
    provider = _document("identity")
    consumer = _document("cache", dependencies=("identity.local",))
    consumer["integration_edges"] = [
        {
            "edge_id": "cache.identity.authorization",
            "provider": "identity",
            "consumer": "cache",
            "contract": "agentic.identity.authority@v1",
            "probe_id": "cache.local",
        }
    ]

    catalog = FileManifestLoader().load_documents([provider, consumer])

    assert catalog.manifests[0].capability == "cache"

    provider["integration_edges"] = consumer.pop("integration_edges")
    with pytest.raises(CatalogValidationError, match="declared by its consumer"):
        FileManifestLoader().load_documents([provider, consumer])


def test_integration_edge_proof_probe_must_be_consumer_owned() -> None:
    provider = _document("identity")
    consumer = _document("cache", dependencies=("identity.local",))
    consumer["integration_edges"] = [
        {
            "edge_id": "cache.identity.authorization",
            "provider": "identity",
            "consumer": "cache",
            "contract": "agentic.identity.authority@v1",
            "probe_id": "identity.local",
        }
    ]

    with pytest.raises(CatalogValidationError, match="must be owned by consumer"):
        FileManifestLoader().load_documents([provider, consumer])
