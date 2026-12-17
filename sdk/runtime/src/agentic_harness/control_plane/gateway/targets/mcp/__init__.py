"""MCP target definitions.

Invocation and scoping live in the sibling ``client`` and ``scoping`` modules
and are intentionally not imported during package initialization.
"""

from agentic_harness.control_plane.gateway.targets.mcp.definition import (
    McpTargetDefinition,
    ToolMetadata,
    ToolScopePolicy,
    ToolTagMatchMode,
)

__all__ = [
    "McpTargetDefinition",
    "ToolMetadata",
    "ToolScopePolicy",
    "ToolTagMatchMode",
]
