"""Composition, profiles, adoption, and integration primitives."""

from agentic_harness.core.adoption import AdoptionStage, CapabilityAdoption, HarnessApplication
from agentic_harness.core.capabilities import (
    CAPABILITIES,
    CAPABILITY_BY_NAME,
    HarnessCapability,
    HarnessDomain,
    HarnessPlane,
    capabilities_for,
)
from agentic_harness.core.composition import HarnessComposition
from agentic_harness.core.control_profiles import ControlMode, ControlProfileManifest
from agentic_harness.core.profiles import (
    CORE_PROFILE,
    FULL_PROFILE,
    PROFILE_GROUPS,
    HarnessProfile,
    build_profile,
)

__all__ = [
    "CAPABILITIES",
    "CAPABILITY_BY_NAME",
    "CORE_PROFILE",
    "FULL_PROFILE",
    "PROFILE_GROUPS",
    "AdoptionStage",
    "CapabilityAdoption",
    "ControlMode",
    "ControlProfileManifest",
    "HarnessApplication",
    "HarnessCapability",
    "HarnessComposition",
    "HarnessDomain",
    "HarnessPlane",
    "HarnessProfile",
    "build_profile",
    "capabilities_for",
]
