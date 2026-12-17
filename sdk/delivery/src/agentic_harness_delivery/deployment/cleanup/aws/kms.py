"""KMS retained-key cleanup adapter."""

from __future__ import annotations

from agentic_harness_delivery.deployment.cleanup.protocols import CleanupContext, CleanupResult
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


class RetainedKmsCleaner:
    """Schedule one exact retained key only in an explicit hard plan."""

    def __init__(self, sweeper: ResourceSweeper) -> None:
        self._sweeper = sweeper

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        if not context.hard:
            raise ValueError("KMS cleanup is permitted only in hard teardown")
        if not bool(resource.metadata.get("retained_from_stack")):
            raise ValueError("KMS cleanup requires retained_from_stack ownership evidence")
        if resource.name in context.protected_kms_keys:
            return CleanupResult(
                tuple(
                    self._sweeper.ensure_retained_kms_key_available(
                        resource.name,
                        resource.region,
                        strict=True,
                    )
                )
            )
        return CleanupResult(
            tuple(self._sweeper.sweep_retained_kms_key(resource.name, resource.region))
        )
