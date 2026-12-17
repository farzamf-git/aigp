"""Build and compute cleanup adapters."""

from agentic_harness_delivery.deployment.cleanup.aws.base import SweeperCleaner
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def codebuild_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_codebuild_project, strict_in_hard=True)


def codebuild_report_group_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_codebuild_report_group, strict_in_hard=True)


def lambda_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_lambda_function, strict_in_hard=True)
