"""Reusable Agent Registry registration, governance, and discovery.

The package is organized by ownership: immutable core records, typed
registration/admission, discovery, governance, provider ports, GA AWS and
in-memory providers, and host-injected integrations. Compatibility facades keep
the established public imports stable without coupling the implementation to a
consumer application.
"""

from agentic_harness.control_plane.registry.agentcore import (
    AgentCoreRegistryAdapter,
    AgentCoreRegistryError,
)
from agentic_harness.control_plane.registry.catalog import (
    Registry,
    RegistryAuditRequirements,
    RegistryContractRequirements,
    RegistryIdentityRequirements,
    RegistryRecord,
    RegistryRecordKind,
    RegistryTelemetryRequirements,
)
from agentic_harness.control_plane.registry.config import BaseRegistryConfig
from agentic_harness.control_plane.registry.governance import RegistryGovernance
from agentic_harness.control_plane.registry.integrations import prompt_reference_validator
from agentic_harness.control_plane.registry.providers.aws import (
    AgentRegistryControlPlane,
    RegistryProviderError,
    RegistryUnavailableError,
)
from agentic_harness.control_plane.registry.registration import (
    AdmissionReport,
    AdmissionViolation,
    AgentCapability,
    AgentManifest,
    AgentSkill,
    ApiManifest,
    AwsRegistryRecordType,
    CustomManifest,
    GatewayManifest,
    HarnessProductionProfile,
    McpServerManifest,
    ModelTargetManifest,
    ProtocolMinimumProfile,
    RegistrationProfile,
    RegistrationRequirements,
    RegistryAdmission,
    RegistryAdmissionError,
    RegistryPublicationService,
    RegistryRecordSpec,
    SkillManifest,
)
from agentic_harness.control_plane.registry.resolver import RuntimeResolver
from agentic_harness.control_plane.registry.telemetry import (
    RegistryTargetEvidence,
    RegistryTelemetryHook,
)

__all__ = [
    "Registry",
    "BaseRegistryConfig",
    "RegistryAuditRequirements",
    "RegistryContractRequirements",
    "RegistryIdentityRequirements",
    "RegistryRecord",
    "RegistryRecordKind",
    "RegistryTelemetryRequirements",
    "RegistryTelemetryHook",
    "RegistryTargetEvidence",
    "AgentCoreRegistryAdapter",
    "AgentCoreRegistryError",
    "RuntimeResolver",
    "AdmissionReport",
    "AdmissionViolation",
    "AgentCapability",
    "AgentManifest",
    "AgentSkill",
    "AgentRegistryControlPlane",
    "ApiManifest",
    "AwsRegistryRecordType",
    "CustomManifest",
    "GatewayManifest",
    "HarnessProductionProfile",
    "McpServerManifest",
    "ModelTargetManifest",
    "ProtocolMinimumProfile",
    "RegistrationProfile",
    "RegistrationRequirements",
    "RegistryAdmission",
    "RegistryAdmissionError",
    "RegistryPublicationService",
    "RegistryGovernance",
    "RegistryProviderError",
    "RegistryRecordSpec",
    "RegistryUnavailableError",
    "SkillManifest",
    "prompt_reference_validator",
]
