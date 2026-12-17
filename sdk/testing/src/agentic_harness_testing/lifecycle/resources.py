"""Deterministic aggregation of resources created by certification probes."""

from __future__ import annotations

from agentic_harness_testing.contracts import ResourceManifest, ResourceReference


def merge_resource_manifest(
    manifest: ResourceManifest,
    resources: tuple[ResourceReference, ...],
) -> ResourceManifest:
    """Return a manifest containing unique, immutable resource ownership."""

    by_id = {item.resource_id: item for item in manifest.resources}
    for resource in resources:
        existing = by_id.get(resource.resource_id)
        if existing is not None and existing != resource:
            raise ValueError(
                f"resource {resource.resource_id!r} was registered with conflicting ownership"
            )
        by_id[resource.resource_id] = resource
    return manifest.model_copy(update={"resources": tuple(by_id[key] for key in sorted(by_id))})


__all__ = ["merge_resource_manifest"]
