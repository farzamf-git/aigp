"""Local backend compatibility name."""

from agentic_harness.execution.durable.persistence import InMemoryDurableStore

LocalDurableBackend = InMemoryDurableStore

__all__ = ["LocalDurableBackend"]
