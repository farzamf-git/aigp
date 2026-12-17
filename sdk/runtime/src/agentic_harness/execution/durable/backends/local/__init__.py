"""Dependency-free local Durable backend."""

from agentic_harness.execution.durable.persistence import InMemoryDurableStore

LocalDurableBackend = InMemoryDurableStore

__all__ = ["InMemoryDurableStore", "LocalDurableBackend"]
