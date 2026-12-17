"""Compatibility facade for AWS destination specifications."""

from agentic_harness.shared.observability.integrations.aws.destinations import (
    AwsDestinationKind,
    AwsDestinationOwnership,
    AwsDestinationSpec,
    AwsTelemetrySignal,
)

__all__ = [
    "AwsDestinationKind",
    "AwsDestinationOwnership",
    "AwsDestinationSpec",
    "AwsTelemetrySignal",
]
