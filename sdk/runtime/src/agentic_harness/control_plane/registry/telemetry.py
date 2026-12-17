"""Compatibility exports for the observability integration."""

from agentic_harness.control_plane.registry.integrations.observability import (
    RegistryTargetEvidence,
    RegistryTelemetryHook,
    emit_target,
)

__all__ = ["RegistryTargetEvidence", "RegistryTelemetryHook", "emit_target"]
