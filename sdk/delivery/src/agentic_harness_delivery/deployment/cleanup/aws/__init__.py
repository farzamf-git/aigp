"""Composable AWS service cleanup registry."""

from agentic_harness_delivery.deployment.cleanup.aws.agentcore import (
    gateway_cleaner,
    memory_cleaner,
    registry_cleaner,
)
from agentic_harness_delivery.deployment.cleanup.aws.cloudformation import CloudFormationCleaner
from agentic_harness_delivery.deployment.cleanup.aws.compute import (
    codebuild_cleaner,
    codebuild_report_group_cleaner,
    lambda_cleaner,
)
from agentic_harness_delivery.deployment.cleanup.aws.containers import ecr_cleaner
from agentic_harness_delivery.deployment.cleanup.aws.data import (
    dynamodb_cleaner,
    s3_cleaner,
    secret_cleaner,
    sqs_cleaner,
)
from agentic_harness_delivery.deployment.cleanup.aws.identity import (
    iam_role_cleaner,
    signing_profile_cleaner,
)
from agentic_harness_delivery.deployment.cleanup.aws.kms import RetainedKmsCleaner
from agentic_harness_delivery.deployment.cleanup.aws.observability import (
    LogGroupPrefixCleaner,
    alarm_cleaner,
    dashboard_cleaner,
    log_group_cleaner,
)
from agentic_harness_delivery.deployment.cleanup.protocols import CleanerRegistry
from agentic_harness_delivery.deployment.contracts.resources import ResourceKind
from agentic_harness_delivery.deployment.teardown import ResourceSweeper


def build_aws_cleanup_registry(sweeper: ResourceSweeper) -> CleanerRegistry:
    """Build the standard registry; hosts may override any resource family."""
    return CleanerRegistry(
        {
            ResourceKind.CLOUDFORMATION_STACK: CloudFormationCleaner(sweeper),
            ResourceKind.ECR_REPOSITORY: ecr_cleaner(sweeper),
            ResourceKind.SIGNING_PROFILE: signing_profile_cleaner(sweeper),
            ResourceKind.CODEBUILD_PROJECT: codebuild_cleaner(sweeper),
            ResourceKind.CODEBUILD_REPORT_GROUP: codebuild_report_group_cleaner(sweeper),
            ResourceKind.LAMBDA_FUNCTION: lambda_cleaner(sweeper),
            ResourceKind.S3_BUCKET: s3_cleaner(sweeper),
            ResourceKind.SQS_QUEUE: sqs_cleaner(sweeper),
            ResourceKind.DYNAMODB_TABLE: dynamodb_cleaner(sweeper),
            ResourceKind.SECRET: secret_cleaner(sweeper),
            ResourceKind.AGENTCORE_MEMORY: memory_cleaner(sweeper),
            ResourceKind.AGENTCORE_GATEWAY: gateway_cleaner(sweeper),
            ResourceKind.AGENTCORE_REGISTRY: registry_cleaner(sweeper),
            ResourceKind.CLOUDWATCH_ALARMS: alarm_cleaner(sweeper),
            ResourceKind.CLOUDWATCH_DASHBOARD: dashboard_cleaner(sweeper),
            ResourceKind.CLOUDWATCH_LOG_GROUP: log_group_cleaner(sweeper),
            ResourceKind.CLOUDWATCH_LOG_PREFIX: LogGroupPrefixCleaner(sweeper),
            ResourceKind.IAM_ROLE: iam_role_cleaner(sweeper),
            ResourceKind.KMS_KEY: RetainedKmsCleaner(sweeper),
        }
    )


__all__ = ["CloudFormationCleaner", "build_aws_cleanup_registry"]
