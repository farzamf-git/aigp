"""Interface definitions, bindings, catalogs, compatibility, and projections."""

from agentic_harness.shared.contracts.interfaces.bindings import BoundInterfaceContract
from agentic_harness.shared.contracts.interfaces.catalog import ContractCatalog
from agentic_harness.shared.contracts.interfaces.compatibility import (
    CompatibilityLevel,
    CompatibilityReport,
    SchemaChange,
    compare_contracts,
)
from agentic_harness.shared.contracts.interfaces.definitions import (
    ErrorContract,
    IdempotencySemantics,
    InterfaceContract,
    InterfaceKind,
    PaginationSemantics,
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
