"""Compatibility imports for MCP tool scoping."""

from agentic_harness.control_plane.gateway.targets.mcp.scoping import (
    ToolAuthorizationPredicate,
    ToolScopeLimitError,
    ToolScopeWarning,
    ToolSelectionEvidence,
    ToolSelectionEvidenceHook,
    require_tool_authorizer,
    select_task_scoped_tools,
)

__all__ = [
    "ToolAuthorizationPredicate",
    "ToolScopeLimitError",
    "ToolScopeWarning",
    "ToolSelectionEvidence",
    "ToolSelectionEvidenceHook",
    "require_tool_authorizer",
    "select_task_scoped_tools",
]
