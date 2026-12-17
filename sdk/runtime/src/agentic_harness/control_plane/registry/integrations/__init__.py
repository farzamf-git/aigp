"""Optional integrations with other AIGP packages."""

from agentic_harness.control_plane.registry.integrations.context import (
    RegistryContextProjection,
    registry_records_to_context_fragments,
)
from agentic_harness.control_plane.registry.integrations.observability import (
    RegistryTargetEvidence,
    RegistryTelemetryHook,
    emit_target,
)
from agentic_harness.control_plane.registry.integrations.prompts import prompt_reference_validator

__all__ = [
    "RegistryTargetEvidence",
    "RegistryTelemetryHook",
    "RegistryContextProjection",
    "emit_target",
    "prompt_reference_validator",
    "registry_records_to_context_fragments",
]
