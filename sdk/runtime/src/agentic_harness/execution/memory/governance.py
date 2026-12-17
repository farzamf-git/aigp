"""Compatibility export for governed memory composition."""

from agentic_harness.execution.memory.governance.isolation import MemoryIsolationPolicy
from agentic_harness.execution.memory.governance.store import GovernedMemoryStore

__all__ = ["GovernedMemoryStore", "MemoryIsolationPolicy"]
