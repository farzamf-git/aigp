"""Compatibility facade for canonical public-interface contracts."""

from agentic_harness.shared.contracts.interfaces import (
    BoundInterfaceContract,
    CompatibilityLevel,
    CompatibilityReport,
    ContractCatalog,
    ErrorContract,
    IdempotencySemantics,
    InterfaceContract,
    InterfaceKind,
    PaginationSemantics,
    SchemaChange,
    compare_contracts,
)

__all__ = [
    "BoundInterfaceContract",
    "CompatibilityLevel",
    "CompatibilityReport",
    "ContractCatalog",
    "ErrorContract",
    "IdempotencySemantics",
    "InterfaceContract",
    "InterfaceKind",
    "PaginationSemantics",
    "SchemaChange",
    "compare_contracts",
]
