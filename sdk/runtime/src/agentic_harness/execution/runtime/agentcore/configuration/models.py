"""AgentCore Runtime host and invocation configuration."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from agentic_harness.shared.config.base import ConfigModel
from agentic_harness.shared.contracts.execution import RuntimeHostKind, RuntimeProtocol


class RuntimeHostSelectionConfig(BaseModel):
    """Consumer-selected host kind; deployment resolves concrete references."""

    kind: RuntimeHostKind = RuntimeHostKind.AGENTCORE
    protocol: RuntimeProtocol = RuntimeProtocol.HTTP
    runtime_arn: str | None = None
    function_arn: str | None = None
    endpoint_url: str | None = None
    gateway_target_ref: str | None = None

    @model_validator(mode="after")
    def _validate_explicit_binding(self) -> RuntimeHostSelectionConfig:
        if self.function_arn is not None and self.kind is not RuntimeHostKind.LAMBDA:
            raise ValueError("function_arn requires Lambda host kind")
        if self.endpoint_url is not None:
            if self.kind is not RuntimeHostKind.HTTP_CONTAINER:
                raise ValueError("endpoint_url requires HTTP-container host kind")
            if not self.endpoint_url.startswith("https://"):
                raise ValueError("runtime host endpoint_url must use HTTPS")
        if self.runtime_arn is not None and self.kind is not RuntimeHostKind.AGENTCORE:
            raise ValueError("runtime_arn requires AgentCore host kind")
        return self


class BaseAgentCoreRuntimeConfig(ConfigModel):
    """Portable AgentCore host and direct-invocation selectors."""

    execution: str = "local"
    agent_runtime_arn: str | None = None
    endpoint_name: str = "DEFAULT"
    agent_runtime_arns: dict[str, str] = Field(default_factory=dict)
    platform_version: str = Field(default="V2", pattern=r"^V[12]$")
    compute_type: str = Field(default="microvm", pattern=r"^(microvm|instances)$")
    reservation_vcpu_seconds: int = Field(default=900, gt=0)
    reservation_memory_gb_seconds: int = Field(default=1800, gt=0)
    capacity_provider_arn: str | None = None
    runtime_v2_regions: list[str] = Field(
        default_factory=lambda: [
            "us-east-1",
            "us-east-2",
            "us-west-2",
            "eu-west-1",
            "ap-northeast-1",
        ]
    )
    runtime_instances_regions: list[str] = Field(default_factory=list)
    hosts: dict[str, RuntimeHostSelectionConfig] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_compute_contract(self) -> BaseAgentCoreRuntimeConfig:
        if self.compute_type == "instances":
            if not self.capacity_provider_arn:
                raise ValueError("Runtime Instances requires capacity_provider_arn")
            if not self.runtime_instances_regions:
                raise ValueError(
                    "Runtime Instances requires an application-verified Region allowlist"
                )
        elif self.capacity_provider_arn:
            raise ValueError("microVM Runtime cannot set capacity_provider_arn")
        return self


__all__ = ["BaseAgentCoreRuntimeConfig", "RuntimeHostSelectionConfig"]
