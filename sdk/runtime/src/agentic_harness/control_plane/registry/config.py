"""Reusable Registry configuration owned by the Registry capability."""

from __future__ import annotations

from pydantic import Field, model_validator

from agentic_harness.shared.config import ConfigModel


class BaseRegistryConfig(ConfigModel):
    """Portable Registry discovery, admission, publication and security settings."""

    enabled: bool = False
    registry_name: str = "agentic-application"
    registry_id: str | None = None
    discovery_enabled: bool = False
    capability_discovery_enabled: bool = False
    fully_dynamic_discovery: bool = False
    admission_profile: str = Field(
        default="protocol-minimum",
        pattern=r"^[a-z0-9][a-z0-9-]{1,63}$",
    )
    cache_ttl_seconds: int = Field(default=60, ge=0, le=3600)
    inbound_authorization: str = Field(
        default="AWS_IAM",
        pattern=r"^(AWS_IAM|CUSTOM_JWT)$",
    )
    jwt_authorizer: dict[str, object] = Field(default_factory=dict)
    auto_approve: bool = False
    kms_key_arn: str | None = None
    organization_auto_detection: bool = False
    tags: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_registry_security(self) -> BaseRegistryConfig:
        if self.inbound_authorization == "CUSTOM_JWT" and not self.jwt_authorizer:
            raise ValueError("CUSTOM_JWT Registry authorization requires jwt_authorizer")
        if self.capability_discovery_enabled and not self.discovery_enabled:
            raise ValueError("capability discovery requires Registry discovery")
        if self.fully_dynamic_discovery and not self.capability_discovery_enabled:
            raise ValueError("fully dynamic discovery requires capability discovery")
        return self


__all__ = ["BaseRegistryConfig"]
