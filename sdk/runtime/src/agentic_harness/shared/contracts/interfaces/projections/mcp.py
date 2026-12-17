"""MCP tool projection for canonical interface contracts."""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.contracts.interfaces.definitions import (
    IdempotencySemantics,
    InterfaceContract,
    InterfaceKind,
)


def project_mcp_tool(contract: InterfaceContract) -> dict[str, Any]:
    """Return an MCP tool definition derived from the canonical contract."""

    contract.require_kind(InterfaceKind.MCP_TOOL)
    return {
        "name": contract.name,
        "title": contract.summary,
        "description": contract.description,
        "inputSchema": contract.input_schema,
        "outputSchema": contract.output_schema,
        "annotations": {
            "readOnlyHint": contract.read_only,
            "destructiveHint": contract.destructive,
            "idempotentHint": contract.idempotency is not IdempotencySemantics.NONE,
            "openWorldHint": contract.open_world,
            "contractRef": contract.ref,
            "semanticOperation": contract.semantic_operation,
            "idempotency": contract.idempotency.value,
        },
    }


__all__ = ["project_mcp_tool"]
