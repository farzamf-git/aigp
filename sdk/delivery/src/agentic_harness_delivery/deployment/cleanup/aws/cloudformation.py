"""CloudFormation stack cleanup adapter."""

from __future__ import annotations

from agentic_harness_delivery.deployment.cleanup.protocols import CleanupContext, CleanupResult
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


class CloudFormationCleaner:
    """Delete a stack and reconcile retained resources in hard mode."""

    def __init__(self, sweeper: ResourceSweeper) -> None:
        self._sweeper = sweeper

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        removed = self._sweeper.sweep_cloudformation_stack(
            resource.name,
            resource.region,
            purge_retained=context.hard,
            protected_kms_keys=set(context.protected_kms_keys),
        )
        return CleanupResult(tuple(removed))
