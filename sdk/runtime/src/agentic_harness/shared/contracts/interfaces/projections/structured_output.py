"""Structured-output projection for canonical interface contracts."""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.contracts.interfaces.definitions import InterfaceContract, InterfaceKind


def project_structured_output(contract: InterfaceContract) -> dict[str, Any]:
    """Return a strict structured-output definition."""

    contract.require_kind(InterfaceKind.STRUCTURED_OUTPUT)
    return {
        "name": contract.name,
        "description": contract.description,
        "schema": contract.output_schema,
        "strict": True,
        "contract_ref": contract.ref,
    }


__all__ = ["project_structured_output"]
