"""AgentCore Runtime target definition."""

from typing import Literal

from agentic_harness.control_plane.gateway.targets.common import DefaultContractTargetDefinition
from agentic_harness.control_plane.gateway.targets.types import TargetProtocol
from agentic_harness.shared.contracts import ContractKind


class RuntimeTargetDefinition(DefaultContractTargetDefinition):
    """AgentCore Runtime target reached through path-based Gateway invocation."""

    contract_kind = ContractKind.AGENT_TO_AGENT
    contract_target = "agent-runtime"

    protocol: Literal[TargetProtocol.AGENTCORE_RUNTIME] = TargetProtocol.AGENTCORE_RUNTIME
    agent_runtime_arn: str | None = None


__all__ = ["RuntimeTargetDefinition"]
