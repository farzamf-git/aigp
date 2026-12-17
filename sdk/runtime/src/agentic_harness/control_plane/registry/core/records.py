"""Provider-neutral catalog records and requirement declarations."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity import TargetIdentityRequirements


class RegistryRecordKind(StrEnum):
    """Kinds available in the provider-neutral catalog."""

    AGENT = "agent"
    RUNTIME = "runtime"
    TOOL = "tool"
    GUARDRAIL = "guardrail"
    GATEWAY = "gateway"
    PROMPT = "prompt"
    CONTRACT = "contract"
    CUSTOM = "custom"


# Compatibility export: Identity owns the canonical schema.
RegistryIdentityRequirements = TargetIdentityRequirements


class RegistryContractRequirements(ImmutableSchema):
    """Contract references a caller must validate outside Registry."""

    request_contract_refs: tuple[str, ...] = ()
    response_contract_refs: tuple[str, ...] = ()
    tool_definition_ref: str | None = Field(default=None, min_length=1, max_length=512)
    mcp_definition_ref: str | None = Field(default=None, min_length=1, max_length=512)
    structured_output_ref: str | None = Field(default=None, min_length=1, max_length=512)
    validation_required: bool = True


class RegistryTelemetryRequirements(ImmutableSchema):
    """Operational evidence requirements declared by a target."""

    event_schema_refs: tuple[str, ...] = ()
    journey_id_required: bool = True
    identity_evidence_required: bool = True
    target_evidence_required: bool = True
    payload_capture_allowed: bool = False


class RegistryAuditRequirements(ImmutableSchema):
    """Durable audit requirements declared for target invocation."""

    event_schema_refs: tuple[str, ...] = ()
    sink_ref: str | None = Field(default=None, min_length=1, max_length=512)
    retention_class: str | None = Field(default=None, min_length=1, max_length=64)
    immutable_required: bool = True
    decision_evidence_required: bool = True


class RegistryRecord(ImmutableSchema):
    """One provider-neutral catalog entry describing a discoverable component."""

    kind: RegistryRecordKind
    name: str = Field(min_length=1, max_length=255)
    ref: str | None = None
    version: str | None = None
    description: str | None = None
    agentcore_backed: bool = False
    identity: RegistryIdentityRequirements | None = None
    contracts: RegistryContractRequirements | None = None
    telemetry: RegistryTelemetryRequirements | None = None
    audit: RegistryAuditRequirements | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str]:
        """The unique ``(kind, name)`` identity for this record."""

        return (str(self.kind), self.name)
