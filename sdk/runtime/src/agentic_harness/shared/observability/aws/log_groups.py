"""Compatibility facade for CloudWatch Logs specifications."""

from agentic_harness.shared.observability.integrations.aws.log_groups import (
    LogGroupClass,
    LogGroupOwnership,
    LogGroupRole,
    LogGroupSpec,
    LogRetentionDays,
)

__all__ = [
    "LogGroupClass",
    "LogGroupOwnership",
    "LogGroupRole",
    "LogGroupSpec",
    "LogRetentionDays",
]
