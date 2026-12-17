"""Stable dependency ordering for provisioning and teardown."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_delivery.deployment.contracts.resources import ResourceInventory, ResourceRef


@dataclass(frozen=True, slots=True)
class DependencyGraph:
    """Validated resource dependency graph."""

    inventory: ResourceInventory

    def __post_init__(self) -> None:
        resources = self.inventory.by_id()
        for resource in self.inventory.resources:
            missing = set(resource.depends_on) - resources.keys()
            if missing:
                raise ValueError(
                    f"resource '{resource.resource_id}' has unknown dependencies: {sorted(missing)}"
                )
        self.deployment_order()

    def deployment_order(self) -> tuple[ResourceRef, ...]:
        """Return producers before consumers, preserving inventory order for peers."""
        resources = self.inventory.by_id()
        pending = {item.resource_id: set(item.depends_on) for item in self.inventory.resources}
        ordered: list[ResourceRef] = []
        while pending:
            ready = [
                item.resource_id
                for item in self.inventory.resources
                if item.resource_id in pending and not pending[item.resource_id]
            ]
            if not ready:
                raise ValueError(f"resource dependency cycle detected: {sorted(pending)}")
            for resource_id in ready:
                ordered.append(resources[resource_id])
                pending.pop(resource_id)
                for dependencies in pending.values():
                    dependencies.discard(resource_id)
        return tuple(ordered)

    def teardown_order(self) -> tuple[ResourceRef, ...]:
        """Return consumers before producers."""
        return tuple(reversed(self.deployment_order()))
