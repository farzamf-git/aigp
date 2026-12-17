"""Typed registration manifests, profiles, admission, and publication."""

from agentic_harness.control_plane.registry.registration.admission import (
    AdmissionReport,
    AdmissionViolation,
    RegistryAdmission,
    RegistryAdmissionError,
)
from agentic_harness.control_plane.registry.registration.compat import (
    AgentCapability,
    RegistryRecordSpec,
)
from agentic_harness.control_plane.registry.registration.manifests import (
    AgentManifest,
    AgentSkill,
    ApiManifest,
    AwsRegistryRecordType,
    CustomManifest,
    GatewayManifest,
    McpServerManifest,
    ModelTargetManifest,
    RegistrationManifest,
    RegistrationRequirements,
    SkillManifest,
)
from agentic_harness.control_plane.registry.registration.profiles import (
    HarnessProductionProfile,
    ProtocolMinimumProfile,
    RegistrationProfile,
)
from agentic_harness.control_plane.registry.registration.publication import (
    RegistryPublicationService,
)

__all__ = [
    "AdmissionReport",
    "AdmissionViolation",
    "AgentCapability",
    "AgentManifest",
    "AgentSkill",
    "ApiManifest",
    "AwsRegistryRecordType",
    "CustomManifest",
    "GatewayManifest",
    "HarnessProductionProfile",
    "McpServerManifest",
    "ModelTargetManifest",
    "ProtocolMinimumProfile",
    "RegistrationManifest",
    "RegistrationProfile",
    "RegistrationRequirements",
    "RegistryAdmission",
    "RegistryAdmissionError",
    "RegistryRecordSpec",
    "RegistryPublicationService",
    "SkillManifest",
]
