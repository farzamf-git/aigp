"""Compatibility exports for the GA AWS provider."""

from agentic_harness.control_plane.registry.providers.aws.discovery import (
    AgentCoreRegistryAdapter,
    AgentCoreRegistryError,
)

__all__ = ["AgentCoreRegistryAdapter", "AgentCoreRegistryError"]
