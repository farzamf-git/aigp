"""Optional AWS-native adapters for governed CI supply chains."""

from agentic_harness_delivery.ci.integrations.aws.assume_role import (
    AssumeRoleHop,
    RefreshableAssumedRoleChain,
    RefreshableAssumedRoleProcess,
    RefreshableAssumedRoleSession,
)
from agentic_harness_delivery.ci.integrations.aws.oci import (
    ImagePreparationEvidence,
    PublishedImage,
    RuntimeImageSpec,
    build_release_images,
    image_specs_from_requirements,
    run_command,
    verify_enhanced_scanning,
    verify_managed_signing,
    wait_for_inspector_scan,
    wait_for_signature,
)
from agentic_harness_delivery.ci.integrations.aws.provenance import (
    OciBuildProvenance,
    describe_build_inputs,
    opaque_build_ref,
    pinned_base_images,
    sha256_file,
)

__all__ = [
    "OciBuildProvenance",
    "AssumeRoleHop",
    "ImagePreparationEvidence",
    "PublishedImage",
    "RefreshableAssumedRoleChain",
    "RefreshableAssumedRoleProcess",
    "RefreshableAssumedRoleSession",
    "RuntimeImageSpec",
    "build_release_images",
    "image_specs_from_requirements",
    "run_command",
    "verify_enhanced_scanning",
    "verify_managed_signing",
    "wait_for_inspector_scan",
    "wait_for_signature",
    "describe_build_inputs",
    "opaque_build_ref",
    "pinned_base_images",
    "sha256_file",
]
