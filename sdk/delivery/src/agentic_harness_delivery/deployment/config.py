"""Deployment-owned security configuration contracts."""

from __future__ import annotations

import re

from pydantic import Field, field_validator

from agentic_harness.shared.config.base import ConfigModel

DEFAULT_CLOUDWATCH_AGENT_IMAGE = "public.ecr.aws/cloudwatch-agent/cloudwatch-agent:1.300072.0b1766"
_VERSION_TAG = re.compile(r"[0-9]+(?:\.[0-9]+){2,}(?:b[0-9]+)?")
_SHA256_DIGEST = re.compile(r"[0-9a-f]{64}")


def validate_collector_image_reference(value: str) -> str:
    """Require a numeric release tag or a complete sha256 image digest."""

    image = value.strip()
    leaf = image.rsplit("/", 1)[-1]
    if "@sha256:" in leaf:
        _, digest = leaf.rsplit("@sha256:", 1)
        pinned = bool(_SHA256_DIGEST.fullmatch(digest))
    else:
        _, separator, tag = leaf.rpartition(":")
        pinned = bool(separator and _VERSION_TAG.fullmatch(tag))
    if not pinned:
        raise ValueError(
            "application_signals_collector_image must use a numeric version tag "
            "or complete sha256 digest"
        )
    return image


class BaseDeploymentSecurityConfig(ConfigModel):
    """Portable deployment-security feature switches."""

    api_host_enable_alb: bool = False
    api_host_enable_tls: bool = False
    api_host_enable_private_subnets: bool = False
    api_host_alb_deletion_protection: bool = False
    api_host_alb_prod_hardening: bool = False
    agentcore_runtime_vpc_enabled: bool = False
    application_signals_collector_image: str = Field(
        default=DEFAULT_CLOUDWATCH_AGENT_IMAGE,
        min_length=1,
        max_length=512,
        description=(
            "Reviewed CloudWatch agent image pinned by version tag or sha256 digest; "
            "mutable latest tags are rejected."
        ),
    )

    @field_validator("application_signals_collector_image")
    @classmethod
    def _collector_image_is_immutable(cls, value: str) -> str:
        return validate_collector_image_reference(value)


__all__ = [
    "BaseDeploymentSecurityConfig",
    "DEFAULT_CLOUDWATCH_AGENT_IMAGE",
    "validate_collector_image_reference",
]
