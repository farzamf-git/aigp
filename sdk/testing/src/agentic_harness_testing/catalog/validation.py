"""Cross-manifest validation for provider-neutral capability catalogs."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PurePosixPath

from agentic_harness_testing.catalog.errors import CatalogValidationError
from agentic_harness_testing.contracts import CapabilityCatalog


def validate_catalog(
    catalog: CapabilityCatalog,
    *,
    catalog_owners: Mapping[str, str] | None = None,
) -> CapabilityCatalog:
    """Validate global references and ownership, returning ``catalog`` unchanged.

    ``catalog_owners`` maps canonical catalog references to their owning
    capability. When omitted, the capability name is its canonical reference.
    This keeps the loader independent from any specific AIGP catalog.
    """

    capabilities = {manifest.capability: manifest for manifest in catalog.manifests}
    if not capabilities:
        raise CatalogValidationError("capability catalog cannot be empty")
    owners = (
        dict(catalog_owners)
        if catalog_owners is not None
        else {capability: capability for capability in capabilities}
    )

    probe_owners: dict[str, str] = {}
    for manifest in catalog.manifests:
        resolved_owner = owners.get(manifest.catalog_ref)
        if resolved_owner is None:
            raise CatalogValidationError(
                f"capability {manifest.capability!r} has unknown catalog_ref "
                f"{manifest.catalog_ref!r}"
            )
        if resolved_owner != manifest.capability:
            raise CatalogValidationError(
                f"catalog_ref {manifest.catalog_ref!r} belongs to "
                f"{resolved_owner!r}, not {manifest.capability!r}"
            )
        _validate_fingerprint_paths(manifest.capability, manifest.fingerprint_paths)
        for probe in manifest.probes:
            previous_owner = probe_owners.setdefault(probe.probe_id, manifest.capability)
            if previous_owner != manifest.capability:
                raise CatalogValidationError(
                    f"probe {probe.probe_id!r} is registered by both "
                    f"{previous_owner!r} and {manifest.capability!r}"
                )

    known_probe_ids = set(probe_owners)
    for manifest in catalog.manifests:
        for probe in manifest.probes:
            unknown = sorted(set(probe.dependencies) - known_probe_ids)
            if unknown:
                raise CatalogValidationError(
                    f"probe {probe.probe_id!r} has unknown dependencies: {unknown}"
                )
        for edge in manifest.integration_edges:
            if edge.provider not in capabilities:
                raise CatalogValidationError(
                    f"integration edge {edge.edge_id!r} has unknown provider {edge.provider!r}"
                )
            if edge.consumer not in capabilities:
                raise CatalogValidationError(
                    f"integration edge {edge.edge_id!r} has unknown consumer {edge.consumer!r}"
                )
            if edge.consumer != manifest.capability:
                raise CatalogValidationError(
                    f"integration edge {edge.edge_id!r} must be declared by its "
                    f"consumer {edge.consumer!r}, not {manifest.capability!r}"
                )
            if edge.probe_id not in known_probe_ids:
                raise CatalogValidationError(
                    f"integration edge {edge.edge_id!r} references unknown probe {edge.probe_id!r}"
                )
            if probe_owners[edge.probe_id] != edge.consumer:
                raise CatalogValidationError(
                    f"integration edge {edge.edge_id!r} proof probe "
                    f"{edge.probe_id!r} must be owned by consumer {edge.consumer!r}"
                )

    return catalog


def _validate_fingerprint_paths(capability: str, paths: tuple[str, ...]) -> None:
    if len(paths) != len(set(paths)):
        raise CatalogValidationError(f"capability {capability!r} has duplicate fingerprint paths")
    for raw_path in paths:
        path = PurePosixPath(raw_path)
        if path.is_absolute() or ".." in path.parts:
            raise CatalogValidationError(
                f"capability {capability!r} has unsafe fingerprint path {raw_path!r}"
            )
