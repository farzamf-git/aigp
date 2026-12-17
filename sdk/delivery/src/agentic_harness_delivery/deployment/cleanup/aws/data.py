"""Data-plane cleanup adapters."""

from agentic_harness_delivery.deployment.cleanup.aws.base import SweeperCleaner
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def s3_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_s3_bucket, strict_in_hard=True)


def dynamodb_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_dynamodb_table, strict_in_hard=True)


def secret_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_secrets_manager_secret, strict_in_hard=True)


def sqs_cleaner(sweeper: ResourceSweeper) -> SweeperCleaner:
    return SweeperCleaner(sweeper.sweep_sqs_queue, strict_in_hard=True)
