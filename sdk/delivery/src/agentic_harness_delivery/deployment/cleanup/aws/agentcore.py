"""Amazon Bedrock AgentCore cleanup adapters."""

from agentic_harness_delivery.deployment.cleanup.aws.base import SweeperCleaner
from agentic_harness_delivery.deployment.cleanup.protocols import CleanupContext, CleanupResult
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def memory_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_memory, strict_in_hard=True)


class AgentCoreGatewayCleaner:
    """Delete a Gateway against ownership facts frozen into the approved plan."""

    def __init__(self, sweeper: ResourceSweeper) -> None:
        self._sweeper = sweeper

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        ownership = resource.metadata.get("agentcore_ownership")
        return CleanupResult(
            tuple(
                self._sweeper.sweep_gateway(
                    resource.name,
                    resource.region,
                    ownership=ownership if isinstance(ownership, dict) else ownership,
                    strict=context.hard,
                )
            )
        )


class AgentCoreRegistryCleaner:
    """Delete a Registry against ownership facts frozen into the approved plan."""

    def __init__(self, sweeper: ResourceSweeper) -> None:
        self._sweeper = sweeper

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        ownership = resource.metadata.get("agentcore_ownership")
        return CleanupResult(
            tuple(
                self._sweeper.sweep_registry(
                    resource.name,
                    resource.region,
                    ownership=ownership if isinstance(ownership, dict) else ownership,
                    strict=context.hard,
                )
            )
        )


def gateway_cleaner(sweeper: ResourceSweeper) -> AgentCoreGatewayCleaner:
    return AgentCoreGatewayCleaner(sweeper)


def registry_cleaner(sweeper: ResourceSweeper) -> AgentCoreRegistryCleaner:
    return AgentCoreRegistryCleaner(sweeper)
