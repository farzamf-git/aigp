"""Compatibility facade for application-bound A2A contracts."""

from agentic_harness.shared.contracts.agents.bindings import BoundAgentContract
from agentic_harness.shared.contracts.agents.catalog import AgentContractCatalog

__all__ = ["AgentContractCatalog", "BoundAgentContract"]
