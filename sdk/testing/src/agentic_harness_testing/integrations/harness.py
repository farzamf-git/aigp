"""Canonical AIGP catalog and profile integration."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any

from agentic_harness import CAPABILITIES, FULL_PROFILE
from agentic_harness_testing._version import __version__
from agentic_harness_testing.catalog import (
    CatalogValidationError,
    FileManifestLoader,
    ManifestDecodeError,
    decode_json,
)
from agentic_harness_testing.contracts import CapabilityCatalog
from agentic_harness_testing.planning import (
    DeterministicCertificationPlanner,
    ProfilePolicy,
    fingerprint_files,
    stable_fingerprint,
)


def canonical_manifest_paths(repository_root: Path) -> tuple[Path, ...]:
    """Resolve exactly one certification manifest for every runtime capability."""

    root = repository_root.resolve()
    paths = tuple(
        root / "blueprints" / capability.folder / "certification" / "manifest.json"
        for capability in CAPABILITIES
    )
    missing = tuple(path.relative_to(root).as_posix() for path in paths if not path.is_file())
    if missing:
        raise FileNotFoundError("missing AIGP certification manifests: " + ", ".join(missing))
    return paths


def canonical_capability_dependencies() -> dict[str, tuple[str, ...]]:
    """Return the canonical profile dependency graph without duplicating it."""

    return {capability.name: capability.dependencies for capability in CAPABILITIES}


def harness_catalog_fingerprint(catalog: CapabilityCatalog) -> str:
    """Return a stable content fingerprint for a validated capability catalog."""

    return stable_fingerprint(
        tuple(
            manifest.model_dump(mode="json")
            for manifest in sorted(catalog.manifests, key=lambda item: item.capability)
        )
    )


def load_packaged_harness_catalog() -> CapabilityCatalog:
    """Load the canonical catalog bundled with the installed Testing SDK."""

    documents = _packaged_manifest_documents()
    if not documents:
        source_root = _editable_source_repository_root()
        if source_root is None:
            raise ManifestDecodeError(
                "installed Testing SDK does not contain its canonical capability catalog"
            )
        return _load_and_validate_catalog(canonical_manifest_paths(source_root))
    catalog = FileManifestLoader(
        catalog_owners={capability.name: capability.name for capability in CAPABILITIES}
    ).load_documents(documents)
    return _validate_canonical_catalog(catalog)


def packaged_harness_catalog_fingerprint() -> str:
    """Fingerprint the exact catalog carried by this Testing SDK release."""

    return harness_catalog_fingerprint(load_packaged_harness_catalog())


def load_harness_catalog(repository_root: Path | None = None) -> CapabilityCatalog:
    """Load source manifests when present, otherwise use installed resources.

    An AIGP source checkout remains strict: if its ``blueprints/`` tree exists,
    every canonical manifest must exist. Consumer repositories without that
    source tree transparently use the catalog shipped in the Testing SDK.
    """

    if repository_root is not None:
        root = repository_root.resolve()
        if (root / "blueprints").is_dir():
            return _load_and_validate_catalog(canonical_manifest_paths(root))
    return load_packaged_harness_catalog()


def _load_and_validate_catalog(paths: tuple[Path, ...]) -> CapabilityCatalog:
    catalog = FileManifestLoader(
        catalog_owners={capability.name: capability.name for capability in CAPABILITIES}
    ).load(paths)
    return _validate_canonical_catalog(catalog)


def _validate_canonical_catalog(catalog: CapabilityCatalog) -> CapabilityCatalog:
    expected = {capability.name for capability in CAPABILITIES}
    actual = {manifest.capability for manifest in catalog.manifests}
    if actual != expected:
        raise CatalogValidationError(
            "AIGP certification catalog differs from CAPABILITIES; "
            f"missing={sorted(expected - actual)}, extra={sorted(actual - expected)}"
        )
    full_profile = set(FULL_PROFILE.capability_names)
    if actual != full_profile:
        raise CatalogValidationError(
            "AIGP certification catalog differs from FULL_PROFILE; "
            f"missing={sorted(full_profile - actual)}, "
            f"extra={sorted(actual - full_profile)}"
        )
    return catalog


def _packaged_manifest_documents() -> tuple[Mapping[str, Any], ...]:
    resource_root = resources.files("agentic_harness_testing").joinpath("_resources", "catalog")
    if not resource_root.is_dir():
        return ()
    documents: list[Mapping[str, Any]] = []
    for resource in sorted(resource_root.iterdir(), key=lambda item: item.name):
        if resource.name.endswith(".json") and resource.is_file():
            documents.append(decode_json(Path(resource.name), resource.read_bytes()))
    return tuple(documents)


def _editable_source_repository_root() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        if (parent / "blueprints").is_dir() and (parent / "sdk").is_dir():
            return parent
    return None


def build_harness_planner(
    repository_root: Path,
    *,
    profiles: Mapping[str, ProfilePolicy] | None = None,
) -> DeterministicCertificationPlanner:
    """Build a deterministic planner bound to current capability source bytes."""

    root = repository_root.resolve()
    source_checkout = (root / "blueprints").is_dir()
    catalog = load_harness_catalog(root)
    if source_checkout:
        artifact_fingerprints = {
            manifest.capability: fingerprint_files(root, manifest.fingerprint_paths)
            for manifest in catalog.manifests
        }
        engine_fingerprint = stable_fingerprint(
            {
                "source": fingerprint_files(
                    root,
                    (
                        "sdk/testing/src/agentic_harness_testing/**",
                        "sdk/testing/pyproject.toml",
                    ),
                ),
                "schemas": fingerprint_files(
                    root,
                    ("sdk/testing/src/agentic_harness_testing/schemas/**",),
                ),
            }
        )
    else:
        artifact_fingerprints = {
            manifest.capability: stable_fingerprint(manifest.model_dump(mode="json"))
            for manifest in catalog.manifests
        }
        engine_fingerprint = stable_fingerprint(
            {
                "distribution": "aigp-agentic-harness-testing",
                "version": __version__,
                "catalog": harness_catalog_fingerprint(catalog),
            }
        )
    return DeterministicCertificationPlanner(
        catalog,
        capability_dependencies=canonical_capability_dependencies(),
        profiles=profiles,
        artifact_fingerprints=artifact_fingerprints,
        engine_fingerprint=engine_fingerprint,
        catalog_owners={capability.name: capability.name for capability in CAPABILITIES},
    )
