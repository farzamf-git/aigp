"""HITL API image requirement for delivery composition."""

from agentic_harness.shared.contracts import DeployableImageRequirement

HITL_API_IMAGE = DeployableImageRequirement(
    name="hitl-api",
    owner="agentic-hitl",
    dockerfile="containers/Dockerfile.hitl-api",
    platform="linux/arm64",
    preparation_ref="hitl-adot-layer",
)

__all__ = ["HITL_API_IMAGE"]
