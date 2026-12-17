"""Typed, provider-neutral registration manifests."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, model_validator

from agentic_harness.control_plane.registry.core.records import (
    RegistryAuditRequirements,
    RegistryContractRequirements,
    RegistryIdentityRequirements,
    RegistryTelemetryRequirements,
)
from agentic_harness.shared.contracts import ImmutableSchema


class AwsRegistryRecordType(StrEnum):
    """GA AWS Agent Registry record types."""

    AGENT = "AGENT"
    MCP = "MCP"
    SKILL = "SKILL"
    CUSTOM = "CUSTOM"
    GATEWAY = "GATEWAY"


class RiskTier(StrEnum):
    """Owner-decided risk tiers recorded on every registry record."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DataClassification(StrEnum):
    """Owner-decided data classes; the stage registries' schema enum (agent-registry.yaml) holds the same values."""

    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


# Agent Registry customMetadata values are strings of at most 128 characters.
_METADATA = Field(default=None, min_length=1, max_length=128)


class RegistrationRequirements(ImmutableSchema):
    """Cross-capability requirements attached to a published target.

    ``descriptors.aws_custom_metadata`` projects the owner, risk and artifact
    fields into the record's ``customMetadata``, so the registry record itself
    carries what its approver decides on.
    """

    owner_ref: str | None = Field(default=None, min_length=1, max_length=128)
    owner_contact: str | None = _METADATA
    use_case_ref: str | None = _METADATA
    environment: str | None = Field(default=None, min_length=1, max_length=64)
    data_classification: str | None = Field(default=None, min_length=1, max_length=64)
    risk_tier: RiskTier | None = None
    keywords: tuple[str, ...] = Field(default=(), max_length=32)
    artifact_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    source_revision: str | None = _METADATA
    publisher: str | None = _METADATA
    identity: RegistryIdentityRequirements | None = None
    contracts: RegistryContractRequirements | None = None
    telemetry: RegistryTelemetryRequirements | None = None
    audit: RegistryAuditRequirements | None = None
    health_ref: str | None = Field(default=None, min_length=1, max_length=512)
    evaluation_ref: str | None = Field(default=None, min_length=1, max_length=512)
    policy_refs: tuple[str, ...] = ()


class Provenance(ImmutableSchema):
    """Provider-neutral source provenance for an auto-detected resource."""

    relation: Literal["DETECTED_FROM"] = "DETECTED_FROM"
    source_id: str = Field(min_length=1, max_length=2048)
    source_type: Literal[
        "AWS::BedrockAgentCore::Runtime",
        "AWS::BedrockAgentCore::Gateway",
    ]
    source_details: dict[str, Any] = Field(default_factory=dict)


class AgentSkill(ImmutableSchema):
    """One advertised A2A skill."""

    skill_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=4096)
    role: str = Field(default="specialist", min_length=1, max_length=64)
    tags: tuple[str, ...] = ()


class BaseRegistrationManifest(ImmutableSchema):
    """Common metadata for every registration intent."""

    record_type: AwsRegistryRecordType
    name: str = Field(
        min_length=1,
        max_length=255,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.\-/]*$",
    )
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=4096)
    version: str = Field(
        default="1.0.0",
        min_length=1,
        max_length=255,
        pattern=r"^[a-zA-Z0-9.-]+$",
    )
    tags: dict[str, str] = Field(default_factory=dict)
    requirements: RegistrationRequirements = Field(default_factory=RegistrationRequirements)
    provenance: tuple[Provenance, ...] = ()


class AgentManifest(BaseRegistrationManifest):
    """A2A agent registration."""

    record_type: Literal[AwsRegistryRecordType.AGENT] = AwsRegistryRecordType.AGENT
    endpoint: str = Field(min_length=1, max_length=2048)
    runtime_arn: str | None = Field(
        default=None, min_length=1, max_length=2048
    )  # unknown before deploy
    protocol_version: str = "0.3.0"
    preferred_transport: str = "JSONRPC"
    default_input_modes: tuple[str, ...] = ("application/json",)
    default_output_modes: tuple[str, ...] = ("application/json",)
    skills: tuple[AgentSkill, ...] = Field(min_length=1)


class McpServerManifest(BaseRegistrationManifest):
    """MCP server and its tool definitions."""

    record_type: Literal[AwsRegistryRecordType.MCP] = AwsRegistryRecordType.MCP
    # MCP server.json 2025-12-11 `name`: reverse-DNS namespace, exactly one "/" (AWS Agent Registry rejects others).
    server_name: str = Field(min_length=3, max_length=200, pattern=r"^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$")
    endpoint: str | None = Field(default=None, min_length=1, max_length=2048)
    server_schema_version: str = "2025-12-11"
    tool_schema_version: str = "2025-11-25"
    tools: tuple[dict[str, Any], ...] = Field(min_length=1)
    synchronization: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _validate_tools(self) -> McpServerManifest:
        for tool in self.tools:
            if not tool.get("name") or not tool.get("description"):
                raise ValueError("every MCP tool requires name and description")
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise ValueError("every MCP tool requires an object inputSchema")
        return self


class SkillManifest(BaseRegistrationManifest):
    """Reusable agent skill definition."""

    record_type: Literal[AwsRegistryRecordType.SKILL] = AwsRegistryRecordType.SKILL
    definition: dict[str, Any] = Field(default_factory=dict)
    documentation: str = Field(min_length=1)
    schema_version: str = "1.0.0"


class CustomManifest(BaseRegistrationManifest):
    """Application-defined JSON descriptor."""

    record_type: Literal[AwsRegistryRecordType.CUSTOM] = AwsRegistryRecordType.CUSTOM
    payload: dict[str, Any] = Field(default_factory=dict)


class GatewayManifest(CustomManifest):
    """Manually published Gateway projection.

    AWS Organizations auto-detection can create service-managed ``GATEWAY``
    records. Manually authored gateway metadata remains a custom record.
    """

    endpoint: str = Field(min_length=1, max_length=2048)
    target_refs: tuple[str, ...] = ()
    authentication: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _project_gateway_payload(self) -> GatewayManifest:
        expected = {
            "kind": "agentcore-gateway",
            "endpoint": self.endpoint,
            "targetRefs": list(self.target_refs),
            "authentication": self.authentication,
        }
        object.__setattr__(self, "payload", {**self.payload, **expected})
        return self


class ApiManifest(CustomManifest):
    """Versioned agentic HTTP API registration."""

    base_url: str = Field(min_length=1, max_length=2048)
    operations: tuple[str, ...] = Field(min_length=1)
    openapi_ref: str = Field(min_length=1, max_length=512)
    authentication: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _project_api_payload(self) -> ApiManifest:
        expected = {
            "kind": "agentic-http-api",
            "baseUrl": self.base_url,
            "operations": list(self.operations),
            "openapi": self.openapi_ref,
            "authentication": self.authentication,
        }
        object.__setattr__(self, "payload", {**self.payload, **expected})
        return self


class ModelTargetManifest(CustomManifest):
    """Governed model/Gateway target registration."""

    model_id: str = Field(min_length=1, max_length=512)
    gateway_target_ref: str = Field(min_length=1, max_length=512)
    contract_ref: str = Field(min_length=1, max_length=512)
    prompt_ref: str | None = None
    guardrail_ref: str | None = None

    @model_validator(mode="after")
    def _project_model_payload(self) -> ModelTargetManifest:
        expected = {
            "kind": "llm-inference",
            "modelId": self.model_id,
            "gatewayTargetRef": self.gateway_target_ref,
            "contractRef": self.contract_ref,
            "promptRef": self.prompt_ref,
            "guardrailRef": self.guardrail_ref,
        }
        object.__setattr__(self, "payload", {**self.payload, **expected})
        return self


RegistrationManifest = (
    AgentManifest
    | McpServerManifest
    | SkillManifest
    | GatewayManifest
    | ApiManifest
    | ModelTargetManifest
    | CustomManifest
)

__all__ = [
    "AgentManifest",
    "AgentSkill",
    "ApiManifest",
    "AwsRegistryRecordType",
    "BaseRegistrationManifest",
    "CustomManifest",
    "GatewayManifest",
    "McpServerManifest",
    "ModelTargetManifest",
    "Provenance",
    "RegistrationManifest",
    "RegistrationRequirements",
    "DataClassification",
    "RiskTier",
    "SkillManifest",
]
