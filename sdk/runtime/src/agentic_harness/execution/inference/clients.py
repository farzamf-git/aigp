"""Bedrock model-plane client accessors over the shared AWS foundation.

Generic clients/resources are owned by :mod:`agentic_harness.shared.aws`. This module exposes
only model-plane accessors. The former ``get_client``/``get_resource`` names are
retained as temporary compatibility aliases.
"""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.aws import RetryMode, sdk_config
from agentic_harness.shared.aws import client as aws_client
from agentic_harness.shared.aws import resource as aws_resource
from agentic_harness.shared.config import AwsEnvironment


def get_boto_config():
    """Compatibility configuration for model-plane adaptive retry."""
    return sdk_config(RetryMode.ADAPTIVE, 5)


def get_client(service_name: str, region_name: str | AwsEnvironment) -> Any:
    """Return a cached boto3 client for ``service_name`` in a region.

    ``region_name`` may be a region string or an :class:`AwsEnvironment` (the
    region is read from it) — this library holds no application default. Callers
    that want a config-derived default resolve it before calling (see the app
    adapter). Examples of ``service_name``: ``"bedrock-runtime"``,
    ``"bedrock-agentcore"``, ``"dynamodb"``, ``"s3"``, ``"secretsmanager"``.
    """
    return aws_client(service_name, region_name)


def get_resource(service_name: str, region_name: str | AwsEnvironment) -> Any:
    """Return a cached boto3 resource for ``service_name`` in a region.

    ``region_name`` may be a region string or an :class:`AwsEnvironment`.
    """
    return aws_resource(service_name, region_name)


def bedrock_runtime_client(region_name: str | AwsEnvironment) -> Any:
    """Return the Bedrock **runtime** invoke client (``bedrock-runtime``)."""
    return aws_client(
        "bedrock-runtime",
        region_name,
        retry_mode=RetryMode.ADAPTIVE,
        throttle_scope="bedrock-runtime:model-inference",
    )


def bedrock_agentcore_client(region_name: str | AwsEnvironment) -> Any:
    """Compatibility AgentCore data-plane accessor.

    AgentCore is not Bedrock Mantle and is not owned by Inference. New callers
    use AgentCore Runtime, Gateway, or Memory adapters directly.
    """
    return aws_client("bedrock-agentcore", region_name)


def bedrock_agentcore_control_client(region_name: str | AwsEnvironment) -> Any:
    """Compatibility AgentCore control-plane accessor."""
    return aws_client("bedrock-agentcore-control", region_name)
