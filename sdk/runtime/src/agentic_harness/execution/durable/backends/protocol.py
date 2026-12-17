"""Backend protocol alias kept separate from persistence ownership."""

from agentic_harness.execution.durable.persistence import DurableStateStore

DurableBackend = DurableStateStore

__all__ = ["DurableBackend"]
