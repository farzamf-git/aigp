"""Common contract-backed target definitions and invocation policies."""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import Field, model_validator

from agentic_harness.control_plane.gateway.errors import GatewayContractError
from agentic_harness.control_plane.gateway.integrations.agentcore_identity import (
    TargetIdentityPolicy,
)
from agentic_harness.control_plane.gateway.integrations.agentcore_policy import (
    NativeAgentCorePolicyBinding,
)
from agentic_harness.control_plane.gateway.targets.credentials import (
    OAuthFlow,
    TargetCredentialPolicy,
)
from agentic_harness.control_plane.gateway.targets.types import TargetProtocol
from agentic_harness.shared.contracts import (
    ComponentContract,
    ContractEnvelope,
    ContractKind,
    ImmutableSchema,
)


class InvocationPolicy(ImmutableSchema):
    """Transport safety and replay semantics for one target."""

    timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    side_effecting: bool = False
    idempotent: bool = False
    allow_streaming: bool = True
    max_request_bytes: int = Field(default=1_048_576, ge=1, le=10_485_760)
    max_response_bytes: int = Field(default=2_097_152, ge=1, le=20_971_520)


_COMPATIBLE_CONTRACTS: dict[TargetProtocol, frozenset[ContractKind]] = {
    TargetProtocol.MCP: frozenset({ContractKind.AGENT_TO_TOOL, ContractKind.TOOL_TO_API}),
    TargetProtocol.AGENTCORE_RUNTIME: frozenset({ContractKind.AGENT_TO_AGENT}),
    TargetProtocol.API: frozenset({ContractKind.AGENT_TO_API, ContractKind.TOOL_TO_API}),
    TargetProtocol.INFERENCE: frozenset({ContractKind.AGENT_TO_MODEL}),
}


class GatewayTargetDefinition(ImmutableSchema):
    """Versioned transport binding for one component contract."""

    name: str = Field(min_length=1, max_length=100, pattern=r"^[0-9A-Za-z][0-9A-Za-z_-]*$")
    protocol: TargetProtocol
    contract: ComponentContract
    description: str = Field(default="", max_length=512)
    definition_version: str = Field(default="v1", min_length=1, max_length=32)
    identity: TargetIdentityPolicy = Field(default_factory=TargetIdentityPolicy)
    credentials: TargetCredentialPolicy = Field(default_factory=TargetCredentialPolicy)
    invocation: InvocationPolicy = Field(default_factory=InvocationPolicy)
    governance: NativeAgentCorePolicyBinding = Field(default_factory=NativeAgentCorePolicyBinding)
    attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_contract_kind(self) -> GatewayTargetDefinition:
        compatible = _COMPATIBLE_CONTRACTS[self.protocol]
        if self.contract.kind not in compatible:
            expected = ", ".join(sorted(kind.value for kind in compatible))
            raise ValueError(
                f"{self.protocol.value} target requires contract kind in {{{expected}}}, "
                f"got {self.contract.kind.value}"
            )
        if self.credentials.oauth_flow in {OAuthFlow.OBO, OAuthFlow.USER_FEDERATION} and (
            not self.identity.require_identity or not self.identity.require_job_authority
        ):
            raise ValueError(
                "user-delegated OAuth targets require identity and durable job authority"
            )
        return self

    @property
    def ref(self) -> str:
        """Stable registry/catalog reference for this target definition."""

        return f"gateway-target:{self.name}@{self.definition_version}"

    def validate_envelope(self, envelope: ContractEnvelope) -> None:
        """Fail closed when a request names a different component contract."""

        if envelope.contract != self.contract.ref:
            raise GatewayContractError(
                f"target {self.name!r} requires contract {self.contract.ref!r}"
            )


class DefaultContractTargetDefinition(GatewayTargetDefinition):
    """Populate a target-kind contract when the consumer omits one."""

    contract_kind: ClassVar[ContractKind]
    contract_source: ClassVar[str] = "agent"
    contract_target: ClassVar[str]

    @model_validator(mode="before")
    @classmethod
    def _supply_contract(cls, value: Any) -> Any:
        if not isinstance(value, dict) or value.get("contract") is not None:
            return value
        data = dict(value)
        name = str(data.get("name") or "target")
        data["contract"] = target_contract(
            name=name,
            kind=cls.contract_kind,
            source=cls.contract_source,
            target=cls.contract_target,
        )
        return data


def target_contract(
    *,
    name: str,
    kind: ContractKind,
    source: str,
    target: str,
    input_schema_ref: str | None = None,
    output_schema_ref: str | None = None,
) -> ComponentContract:
    """Build a default contract for a target-kind definition."""

    return ComponentContract(
        name=f"gateway-{name}",
        kind=kind,
        source=source,
        target=target,
        input_schema_ref=input_schema_ref,
        output_schema_ref=output_schema_ref,
        description=f"Gateway boundary contract for {name}",
    )


def invocation_envelope(
    definition: GatewayTargetDefinition,
    payload: dict[str, Any] | None,
    *,
    correlation_id: str | None = None,
) -> ContractEnvelope:
    """Build and validate the standard envelope used before wire serialization."""

    envelope = ContractEnvelope(
        contract=definition.contract.ref,
        correlation_id=correlation_id,
        payload=dict(payload or {}),
        attributes={"gateway_target_ref": definition.ref},
    )
    definition.validate_envelope(envelope)
    return envelope


__all__ = [
    "DefaultContractTargetDefinition",
    "GatewayTargetDefinition",
    "InvocationPolicy",
    "invocation_envelope",
    "target_contract",
]
