"""AgentCore Runtime image requirements contributed to delivery tooling."""

from agentic_harness.shared.contracts import DeployableImageRequirement

AGENTCORE_RUNTIME_IMAGE = DeployableImageRequirement(
    name="agentcore",
    owner="agentic-agentcore-runtime",
    dockerfile="containers/Dockerfile.agentcore",
    platform="linux/arm64",
)

__all__ = ["AGENTCORE_RUNTIME_IMAGE"]
