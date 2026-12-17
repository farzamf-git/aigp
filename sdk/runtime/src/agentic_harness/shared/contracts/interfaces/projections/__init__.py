"""Provider-neutral projections of canonical interface contracts."""

from agentic_harness.shared.contracts.interfaces.projections.mcp import project_mcp_tool
from agentic_harness.shared.contracts.interfaces.projections.openapi import project_api_operation
from agentic_harness.shared.contracts.interfaces.projections.structured_output import (
    project_structured_output,
)
from agentic_harness.shared.contracts.interfaces.projections.tool import project_tool

__all__ = [
    "project_api_operation",
    "project_mcp_tool",
    "project_structured_output",
    "project_tool",
]
