"""MCP target and deterministic tool-exposure definitions."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator

from agentic_harness.control_plane.gateway.targets.common import DefaultContractTargetDefinition
from agentic_harness.control_plane.gateway.targets.types import TargetProtocol
from agentic_harness.shared.contracts import ContractKind, ImmutableSchema


class ToolTagMatchMode(StrEnum):
    """How requested task or capability tags match declared tool metadata."""

    ANY = "any"
    ALL = "all"


class ToolMetadata(ImmutableSchema):
    """Content-free metadata used to narrow one target-declared tool."""

    name: str = Field(min_length=1, max_length=256)
    task_tags: tuple[str, ...] = ()
    capability_tags: tuple[str, ...] = ()

    @field_validator("task_tags", "capability_tags")
    @classmethod
    def _canonical_tags(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        tags = tuple(sorted({tag.strip().lower() for tag in value if tag.strip()}))
        if any(len(tag) > 128 for tag in tags):
            raise ValueError("tool scope tags must be at most 128 characters")
        return tags


class ToolScopePolicy(ImmutableSchema):
    """Deterministic task-scoping and bounded tool-exposure policy."""

    task_match: ToolTagMatchMode = ToolTagMatchMode.ANY
    capability_match: ToolTagMatchMode = ToolTagMatchMode.ANY
    warning_limit: int = Field(default=10, ge=1, le=1_000)
    hard_limit: int = Field(default=25, ge=1, le=1_000)
    emit_runtime_warning: bool = True

    @model_validator(mode="after")
    def _validate_limits(self) -> ToolScopePolicy:
        if self.warning_limit > self.hard_limit:
            raise ValueError("tool scope warning_limit must not exceed hard_limit")
        return self


class McpTargetDefinition(DefaultContractTargetDefinition):
    """MCP tool target backed by Lambda or an HTTPS MCP server."""

    contract_kind = ContractKind.AGENT_TO_TOOL
    contract_target = "mcp-tool"

    protocol: Literal[TargetProtocol.MCP] = TargetProtocol.MCP
    tool_names: tuple[str, ...] = ()
    tool_metadata: tuple[ToolMetadata, ...] = ()
    tool_scope: ToolScopePolicy | None = None
    endpoint: str | None = None
    lambda_arn: str | None = None
    allowed_request_headers: tuple[str, ...] = ()

    @field_validator("endpoint")
    @classmethod
    def _https_endpoint(cls, value: str | None) -> str | None:
        if value is not None and urlparse(value).scheme.lower() != "https":
            raise ValueError("MCP target endpoints must use HTTPS")
        return value

    @model_validator(mode="after")
    def _validate_tool_metadata(self) -> McpTargetDefinition:
        metadata_names = [item.name for item in self.tool_metadata]
        if len(metadata_names) != len(set(metadata_names)):
            raise ValueError("MCP tool metadata names must be unique")
        if self.tool_names:
            undeclared = [
                name
                for name in metadata_names
                if not _tool_name_is_declared(name, self.tool_names, self.name)
            ]
            if undeclared:
                raise ValueError("MCP tool metadata must not name undeclared tools")
        return self


def _tool_name_is_declared(
    name: str,
    declared_names: tuple[str, ...],
    target_name: str,
) -> bool:
    """Match exact or Gateway-qualified names without widening the declaration."""

    if name in declared_names:
        return True
    name_parts = name.split("___")
    return any(
        len(declared.split("___")) == 1
        and name_parts[-1] == declared
        and all(namespace == target_name for namespace in name_parts[:-1])
        for declared in declared_names
    )


__all__ = [
    "McpTargetDefinition",
    "ToolMetadata",
    "ToolScopePolicy",
    "ToolTagMatchMode",
]
