"""Logical-agent, workload, and exact actor-binding models."""

from __future__ import annotations

from enum import StrEnum

from pydantic import model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class WorkloadKind(StrEnum):
    IAM = "iam"
    AGENTCORE = "agentcore"
    EC2 = "ec2"
    ECS = "ecs"
    LAMBDA = "lambda"
    TEMPORAL = "temporal"
    OPERATOR = "operator"
    LOCAL = "local"


class AgentIdentity(ImmutableSchema):
    """Logical agent identity bound to an immutable deployment."""

    agent_id: str
    agent_version: str | None = None
    runtime_arn: str | None = None
    runtime_endpoint: str | None = None
    image_digest: str | None = None
    release_id: str | None = None
    capability_set_id: str | None = None
    capabilities: tuple[str, ...] = ()


class WorkloadIdentity(ImmutableSchema):
    """The authenticated compute identity for the current hop."""

    workload_id: str
    kind: WorkloadKind
    role_arn: str | None = None
    agentcore_workload_arn: str | None = None
    account_id: str | None = None
    region: str | None = None
    environment: str | None = None
    runtime_arn: str | None = None
    attestation_source: str | None = None


class ActorBinding(ImmutableSchema):
    """Bind a logical agent to the exact workload and deployment executing it."""

    agent_id: str | None = None
    workload_id: str | None = None
    agent_version: str | None = None
    capability_set_id: str | None = None
    agentcore_workload_arn: str | None = None
    role_arn: str | None = None
    runtime_arn: str | None = None
    release_id: str | None = None
    image_digest: str | None = None
    account_id: str | None = None
    region: str | None = None
    environment: str | None = None
    attestation_source: str | None = None
    capabilities: tuple[str, ...] = ()
    compatibility_binding: bool = False

    @model_validator(mode="after")
    def validate_identity_anchor(self) -> ActorBinding:
        if self.agent_id is None and self.workload_id is None:
            raise ValueError("ActorBinding requires agent_id or workload_id")
        if not self.compatibility_binding and (self.agent_id is None or self.workload_id is None):
            raise ValueError(
                "exact ActorBinding requires both agent_id and workload_id; "
                "use compatibility_binding only while reading legacy authorities"
            )
        return self

    @classmethod
    def from_identities(
        cls,
        agent: AgentIdentity | None,
        workload: WorkloadIdentity | None,
    ) -> ActorBinding | None:
        """Create current-hop evidence without inventing missing identity facts."""
        if agent is None and workload is None:
            return None
        return cls(
            agent_id=agent.agent_id if agent else None,
            workload_id=workload.workload_id if workload else None,
            agent_version=agent.agent_version if agent else None,
            capability_set_id=agent.capability_set_id if agent else None,
            agentcore_workload_arn=(workload.agentcore_workload_arn if workload else None),
            role_arn=workload.role_arn if workload else None,
            runtime_arn=(
                workload.runtime_arn
                if workload and workload.runtime_arn
                else agent.runtime_arn
                if agent
                else None
            ),
            release_id=agent.release_id if agent else None,
            image_digest=agent.image_digest if agent else None,
            account_id=workload.account_id if workload else None,
            region=workload.region if workload else None,
            environment=workload.environment if workload else None,
            attestation_source=workload.attestation_source if workload else None,
            capabilities=agent.capabilities if agent else (),
            compatibility_binding=agent is None or workload is None,
        )

    def matches(self, actual: ActorBinding | None) -> bool:
        """Return true when every declared binding fact matches current evidence."""
        if actual is None:
            return False
        scalar_fields = (
            "agent_id",
            "workload_id",
            "agent_version",
            "capability_set_id",
            "agentcore_workload_arn",
            "role_arn",
            "runtime_arn",
            "release_id",
            "image_digest",
            "account_id",
            "region",
            "environment",
            "attestation_source",
        )
        if any(
            getattr(self, name) is not None and getattr(self, name) != getattr(actual, name)
            for name in scalar_fields
        ):
            return False
        return not self.capabilities or set(self.capabilities).issubset(actual.capabilities)


__all__ = [
    "ActorBinding",
    "AgentIdentity",
    "WorkloadIdentity",
    "WorkloadKind",
]
