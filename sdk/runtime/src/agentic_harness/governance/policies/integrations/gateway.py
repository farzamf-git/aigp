"""Native AgentCore Gateway policy association contracts."""

from enum import StrEnum

from pydantic import Field

from agentic_harness.governance.policies.contracts.dogwood import PolicySessionContext
from agentic_harness.shared.contracts import ImmutableSchema


class GatewayPolicyAssociationMode(StrEnum):
    """Native Gateway association rollout mode."""

    LOG_ONLY = "LOG_ONLY"
    ENFORCE = "ENFORCE"


class GatewayPolicyAssociation(ImmutableSchema):
    """Policy engine association rendered directly into Gateway configuration."""

    policy_engine_arn: str = Field(pattern=r"^arn:")
    mode: GatewayPolicyAssociationMode = GatewayPolicyAssociationMode.LOG_ONLY

    def as_sdk(self) -> dict:
        """Render the native Gateway association—no local interceptor."""

        return {
            "arn": self.policy_engine_arn,
            "mode": self.mode.value,
        }


def policy_session_headers(session_id: str) -> dict[str, str]:
    """Render the public AgentCore session header for a Gateway invocation."""

    return PolicySessionContext(session_id=session_id).as_headers()
