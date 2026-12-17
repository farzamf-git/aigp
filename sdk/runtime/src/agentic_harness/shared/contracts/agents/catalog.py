"""Fail-closed catalog for application-bound agent contracts."""

from __future__ import annotations

from collections.abc import Iterable

from agentic_harness.shared.contracts.agents.bindings import BoundAgentContract


class AgentContractCatalog:
    """Resolve active A2A contracts without trusting payload-selected schemas."""

    def __init__(self, contracts: Iterable[BoundAgentContract] = ()) -> None:
        self._by_ref: dict[str, BoundAgentContract] = {}
        self._by_name: dict[str, BoundAgentContract] = {}
        self._by_target: dict[str, BoundAgentContract] = {}
        for contract in contracts:
            self.register(contract)

    def register(self, contract: BoundAgentContract) -> None:
        """Register one active contract, rejecting ambiguous bindings."""

        definition = contract.definition
        if contract.ref in self._by_ref:
            raise ValueError(f"duplicate agent contract reference {contract.ref!r}")
        if definition.name in self._by_name:
            raise ValueError(f"duplicate active agent contract name {definition.name!r}")
        if definition.target in self._by_target:
            raise ValueError(f"duplicate active agent contract target {definition.target!r}")
        self._by_ref[contract.ref] = contract
        self._by_name[definition.name] = contract
        self._by_target[definition.target] = contract

    def resolve(self, ref_or_name: str) -> BoundAgentContract:
        """Resolve by stable reference or active contract name."""

        contract = self._by_ref.get(ref_or_name) or self._by_name.get(ref_or_name)
        if contract is None:
            raise KeyError(f"unknown agent contract {ref_or_name!r}")
        return contract

    def for_target(self, target: str) -> BoundAgentContract:
        """Resolve the single active contract for a receiving component."""

        try:
            return self._by_target[target]
        except KeyError as exc:
            raise KeyError(f"unknown agent contract target {target!r}") from exc

    def contracts(self) -> tuple[BoundAgentContract, ...]:
        """Return contracts in registration order."""

        return tuple(self._by_ref.values())


__all__ = ["AgentContractCatalog"]
