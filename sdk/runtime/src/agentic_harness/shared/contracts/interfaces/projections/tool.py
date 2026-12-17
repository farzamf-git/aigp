"""Generic model-tool projection for canonical interface contracts."""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.contracts.interfaces.definitions import InterfaceContract, InterfaceKind


def project_tool(contract: InterfaceContract) -> dict[str, Any]:
    """Return a generic model-tool definition."""

    contract.require_kind(InterfaceKind.TOOL)
    return {
        "name": contract.name,
        "description": contract.description,
        "input_schema": contract.input_schema,
        "output_schema": contract.output_schema,
        "contract_ref": contract.ref,
    }


__all__ = ["project_tool"]
