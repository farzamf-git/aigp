"""Lightweight composition core for modular AIGP adoption."""

from agentic_harness._version import __version__
from agentic_harness.core.adoption import (
    AdoptionStage,
    CapabilityAdoption,
    HarnessApplication,
)
from agentic_harness.core.capabilities import (
    CAPABILITIES,
    CAPABILITY_BY_NAME,
    HarnessCapability,
    HarnessDomain,
    HarnessPlane,
    capabilities_for,
)
from agentic_harness.core.composition import HarnessComposition
from agentic_harness.core.execution import (
    HarnessExecutionContext,
    HarnessExecutionScope,
    current_execution_context,
)
from agentic_harness.core.integrations import (
    IDENTITY_OBSERVABILITY_INTEGRATION,
    EvidenceScopeFactory,
    IdentityContextProvider,
    IdentityEvidenceProjector,
    IdentityObservabilityBridge,
    IdentityObservation,
    IntegrationDefinition,
    IntegrationRegistry,
)
from agentic_harness.core.profiles import (
    CORE_PROFILE,
    FULL_PROFILE,
    PROFILE_GROUPS,
    HarnessProfile,
    build_profile,
)
from agentic_harness.shared.contracts import IntegrationStatus

__all__ = [
    "CAPABILITIES",
    "CAPABILITY_BY_NAME",
    "CORE_PROFILE",
    "FULL_PROFILE",
    "IDENTITY_OBSERVABILITY_INTEGRATION",
    "PROFILE_GROUPS",
    "AdoptionStage",
    "CapabilityAdoption",
    "EvidenceScopeFactory",
    "HarnessApplication",
    "HarnessCapability",
    "HarnessComposition",
    "HarnessDomain",
    "HarnessExecutionContext",
    "HarnessExecutionScope",
    "HarnessPlane",
    "HarnessProfile",
    "IdentityContextProvider",
    "IdentityEvidenceProjector",
    "IdentityObservation",
    "IdentityObservabilityBridge",
    "IntegrationDefinition",
    "IntegrationRegistry",
    "IntegrationStatus",
    "build_profile",
    "capabilities_for",
    "current_execution_context",
    "__version__",
]
