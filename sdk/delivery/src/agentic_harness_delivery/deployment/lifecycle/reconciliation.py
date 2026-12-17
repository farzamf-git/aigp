"""Inventory reconciliation."""

from __future__ import annotations

from agentic_harness_delivery.deployment.contracts import ResourceInventory
from agentic_harness_delivery.deployment.planning.diff import InventoryDiff, diff_inventories


class ReconciliationEngine:
    """Compare provider inventory with declared application intent."""

    def reconcile(
        self,
        desired: ResourceInventory,
        current: ResourceInventory,
    ) -> InventoryDiff:
        return diff_inventories(desired, current)
