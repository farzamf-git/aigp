"""Container artifact cleanup adapters."""

from agentic_harness_delivery.deployment.cleanup.aws.base import SweeperCleaner
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def ecr_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_ecr_repository, strict_in_hard=True)
