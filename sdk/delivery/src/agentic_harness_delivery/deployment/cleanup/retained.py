"""Public retained-resource reconciliation boundary."""

from __future__ import annotations

from typing import Any

from agentic_harness_delivery.deployment.teardown import ResourceSweeper


class RetainedResourceReconciler:
    """Reconcile exact CloudFormation-retained resources with KMS last."""

    def __init__(self, sweeper: ResourceSweeper) -> None:
        self._sweeper = sweeper

    def reconcile(
        self,
        resources: list[dict[str, Any]],
        region: str,
        *,
        protected_kms_keys: set[str] | None = None,
    ) -> list[str]:
        """Use the public sweeper boundary rather than implementation internals."""
        return self._sweeper.purge_retained_stack_resources(
            resources,
            region,
            protected_kms_keys=protected_kms_keys,
        )
