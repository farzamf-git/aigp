"""Target-kind vocabulary shared by definitions and AgentCore integrations."""

from enum import StrEnum


class TargetProtocol(StrEnum):
    """Concrete AgentCore Gateway target kind."""

    MCP = "mcp"
    AGENTCORE_RUNTIME = "agentcore_runtime"
    API = "api"
    INFERENCE = "inference"


__all__ = ["TargetProtocol"]
