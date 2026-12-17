"""AWS runtime binding models and ambient credential discovery."""

from agentic_harness.shared.config.base import (
    AwsEnvironment,
    AwsRegionOrEnvironment,
    as_region,
    client_kwargs,
)
from agentic_harness.shared.config.credentials import resolve_aws_environment

__all__ = [
    "AwsEnvironment",
    "AwsRegionOrEnvironment",
    "as_region",
    "client_kwargs",
    "resolve_aws_environment",
]
