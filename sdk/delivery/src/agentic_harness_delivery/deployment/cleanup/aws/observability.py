"""CloudWatch cleanup adapters."""

from agentic_harness_delivery.deployment.cleanup.aws.base import SweeperCleaner
from agentic_harness_delivery.deployment.cleanup.protocols import CleanupContext, CleanupResult
from agentic_harness_delivery.deployment.contracts.resources import ResourceRef
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def alarm_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_cloudwatch_alarms)


def dashboard_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_dashboard)


def log_group_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_log_group)


class LogGroupPrefixCleaner:
    """Delete AWS-generated log groups only with an explicit ownership marker."""

    def __init__(self, sweeper: ResourceSweeper) -> None:
        self._sweeper = sweeper

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult:
        del context
        marker = str(resource.metadata.get("ownership_marker", ""))
        if not marker:
            raise ValueError("log-group prefix cleanup requires ownership_marker metadata")
        return CleanupResult(
            tuple(
                self._sweeper.sweep_log_groups_by_prefix(
                    resource.name,
                    resource.region,
                    ownership_marker=marker,
                    strict=True,
                )
            )
        )
