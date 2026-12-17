"""Compatibility exports for catalog models and the memory provider."""

from agentic_harness.control_plane.registry.core.records import (
    RegistryAuditRequirements,
    RegistryContractRequirements,
    RegistryIdentityRequirements,
    RegistryRecord,
    RegistryRecordKind,
    RegistryTelemetryRequirements,
)
from agentic_harness.control_plane.registry.providers.memory.catalog import Registry

__all__ = [
    "Registry",
    "RegistryAuditRequirements",
    "RegistryContractRequirements",
    "RegistryIdentityRequirements",
    "RegistryRecord",
    "RegistryRecordKind",
    "RegistryTelemetryRequirements",
]
