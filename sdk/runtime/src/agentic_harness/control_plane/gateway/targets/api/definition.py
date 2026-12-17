"""Imported API Gateway target definition."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import model_validator

from agentic_harness.control_plane.gateway.targets.common import DefaultContractTargetDefinition
from agentic_harness.control_plane.gateway.targets.mcp.definition import (
    ToolMetadata,
    ToolScopePolicy,
)
from agentic_harness.control_plane.gateway.targets.types import TargetProtocol
from agentic_harness.shared.contracts import ContractKind


class ApiGatewayTargetDefinition(DefaultContractTargetDefinition):
    """IAM-protected API Gateway target exposed through AgentCore Gateway."""

    contract_kind = ContractKind.AGENT_TO_API
    contract_target = "agentic-api"

    protocol: Literal[TargetProtocol.API] = TargetProtocol.API
    rest_api_id: str
    stage: str
    tool_filters: tuple[dict[str, Any], ...] = ()
    tool_metadata: tuple[ToolMetadata, ...] = ()
    tool_scope: ToolScopePolicy | None = None

    @model_validator(mode="after")
    def _unique_tool_metadata(self) -> ApiGatewayTargetDefinition:
        metadata_names = [item.name for item in self.tool_metadata]
        if len(metadata_names) != len(set(metadata_names)):
            raise ValueError("API tool metadata names must be unique")
        return self


__all__ = ["ApiGatewayTargetDefinition"]
