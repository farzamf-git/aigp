"""Desired/current inventory comparison."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_delivery.deployment.contracts.resources import ResourceInventory, ResourceRef


@dataclass(frozen=True, slots=True)
class InventoryDiff:
    """Resources to create, retain, or remove."""

    create: tuple[ResourceRef, ...]
    retain: tuple[ResourceRef, ...]
    remove: tuple[ResourceRef, ...]


def diff_inventories(desired: ResourceInventory, current: ResourceInventory) -> InventoryDiff:
    """Compare inventories by exact resource id and immutable intent."""
    desired_by_id = desired.by_id()
    current_by_id = current.by_id()
    return InventoryDiff(
        create=tuple(
            resource
            for resource in desired.resources
            if current_by_id.get(resource.resource_id) != resource
        ),
        retain=tuple(
            resource
            for resource in desired.resources
            if current_by_id.get(resource.resource_id) == resource
        ),
        remove=tuple(
            resource for resource in current.resources if resource.resource_id not in desired_by_id
        ),
    )
