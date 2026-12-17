"""Compatibility facade for storage-owned health adapters."""

from agentic_harness.governance.health.storage.backends import (
    DynamoDBHealthStore,
    InMemoryHealthStore,
)

__all__ = ["DynamoDBHealthStore", "InMemoryHealthStore"]
