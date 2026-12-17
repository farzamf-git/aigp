"""Fail-closed catalog for serializable interface definitions."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agentic_harness.shared.contracts.interfaces.definitions import InterfaceContract


class ContractCatalog:
    """In-memory catalog with uniqueness and semantic-operation lookup."""

    def __init__(self, contracts: Iterable[InterfaceContract] = ()) -> None:
        self._by_ref: dict[str, InterfaceContract] = {}
        self._by_name: dict[str, InterfaceContract] = {}
        for contract in contracts:
            self.register(contract)

    def register(self, contract: InterfaceContract) -> None:
        """Register one active contract, rejecting ambiguous definitions."""

        if contract.ref in self._by_ref:
            raise ValueError(f"duplicate contract reference {contract.ref!r}")
        if contract.name in self._by_name:
            raise ValueError(f"duplicate active contract name {contract.name!r}")
        self._by_ref[contract.ref] = contract
        self._by_name[contract.name] = contract

    def resolve(self, ref_or_name: str) -> InterfaceContract:
        """Resolve by stable reference or active name."""

        try:
            return self._by_ref.get(ref_or_name) or self._by_name[ref_or_name]
        except KeyError as exc:
            raise KeyError(f"unknown interface contract {ref_or_name!r}") from exc

    def contracts(self) -> tuple[InterfaceContract, ...]:
        """Return contracts in registration order."""

        return tuple(self._by_ref.values())

    def for_semantic_operation(self, operation: str) -> tuple[InterfaceContract, ...]:
        """Return every transport projection of one semantic operation."""

        return tuple(
            contract
            for contract in self._by_ref.values()
            if contract.semantic_operation == operation
        )

    def manifest(self) -> dict[str, Any]:
        """Return a stable, serializable catalog manifest."""

        return {
            "schema_version": "1",
            "contracts": [
                contract.model_dump(mode="json")
                for contract in sorted(self._by_ref.values(), key=lambda item: item.ref)
            ],
        }


__all__ = ["ContractCatalog"]
