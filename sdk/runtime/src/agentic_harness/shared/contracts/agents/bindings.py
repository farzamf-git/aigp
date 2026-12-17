"""Application-extensible typed contracts for agent-to-agent boundaries.

The reusable platform owns the binding and validation mechanism. Applications
own the concrete Pydantic input/output models and bind them to a payload-neutral
``ComponentContract``. The on-wire ``AgentInvocation`` and ``AgentOutcome``
shapes therefore remain stable while every domain payload is validated at both
ends of the handoff.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from agentic_harness.shared.contracts.agents.messages import (
    AgentContextMetadata,
    AgentInvocation,
    AgentOutcome,
    AgentSuccess,
    validate_agent_outcome,
)
from agentic_harness.shared.contracts.components.definitions import ComponentContract, ContractKind
from agentic_harness.shared.contracts.evidence.models import SafeReference


class BoundAgentContract[InputModel: BaseModel, OutputModel: BaseModel]:
    """Bind one generic A2A definition to application-owned Pydantic models."""

    def __init__(
        self,
        definition: ComponentContract,
        *,
        input_model: type[InputModel],
        output_model: type[OutputModel],
    ) -> None:
        if definition.kind is not ContractKind.AGENT_TO_AGENT:
            raise ValueError("bound agent contract must use kind=agent_to_agent")
        if not definition.input_schema_ref or not definition.output_schema_ref:
            raise ValueError("bound agent contract requires input and output schema references")
        self.definition = definition
        self.input_model = input_model
        self.output_model = output_model

    @property
    def ref(self) -> str:
        """Return the stable versioned contract reference."""

        return self.definition.ref

    def validate_input(self, value: Any) -> InputModel:
        """Validate an application-owned request model."""

        if isinstance(value, BaseModel):
            value = value.model_dump(mode="python")
        return self.input_model.model_validate(value)

    def validate_output(self, value: Any) -> OutputModel:
        """Validate an application-owned result model."""

        if isinstance(value, BaseModel):
            value = value.model_dump(mode="python")
        return self.output_model.model_validate(value)

    def dump_input(self, value: Any) -> dict[str, Any]:
        """Validate and serialize an input as the object-shaped wire payload."""

        payload = self.validate_input(value).model_dump(mode="json")
        if not isinstance(payload, dict):  # Defensive if a custom root model is supplied.
            raise TypeError("agent contract input must serialize to a JSON object")
        return payload

    def dump_output(self, value: Any) -> dict[str, Any]:
        """Validate and serialize an output as the object-shaped wire result."""

        result = self.validate_output(value).model_dump(mode="json")
        if not isinstance(result, dict):
            raise TypeError("agent contract output must serialize to a JSON object")
        return result

    def invocation(
        self,
        value: Any,
        *,
        invocation_id: str,
        correlation_id: str,
        causation_id: str | None = None,
        identity_references: tuple[SafeReference, ...] = (),
        context: AgentContextMetadata | None = None,
    ) -> AgentInvocation:
        """Build a strict invocation after validating the domain input."""

        return AgentInvocation(
            invocation_id=invocation_id,
            contract_ref=self.ref,
            correlation_id=correlation_id,
            causation_id=causation_id,
            source=self.definition.source,
            target=self.definition.target,
            identity_references=identity_references,
            context=context or AgentContextMetadata(schema_ref=self.definition.input_schema_ref),
            payload=self.dump_input(value),
        )

    def validate_invocation(self, value: AgentInvocation | object) -> InputModel:
        """Validate envelope routing metadata and its application-owned input."""

        invocation = (
            value if isinstance(value, AgentInvocation) else AgentInvocation.model_validate(value)
        )
        if invocation.contract_ref != self.ref:
            raise ValueError("agent invocation contract reference does not match binding")
        if invocation.source != self.definition.source:
            raise ValueError("agent invocation source does not match binding")
        if invocation.target != self.definition.target:
            raise ValueError("agent invocation target does not match binding")
        return self.validate_input(invocation.payload)

    def success(self, invocation: AgentInvocation, value: Any) -> AgentSuccess:
        """Build a correlated success outcome after validating the result."""

        self.validate_invocation(invocation)
        return AgentSuccess(
            invocation_id=invocation.invocation_id,
            contract_ref=invocation.contract_ref,
            correlation_id=invocation.correlation_id,
            identity_references=invocation.identity_references,
            result=self.dump_output(value),
        )

    def validate_success(
        self,
        value: AgentOutcome | object,
        *,
        invocation: AgentInvocation | None = None,
    ) -> OutputModel:
        """Validate a successful outcome and its correlation to the invocation."""

        outcome = value if isinstance(value, AgentSuccess) else validate_agent_outcome(value)
        if not isinstance(outcome, AgentSuccess):
            raise RuntimeError(f"A2A agent returned {outcome.outcome}")
        if outcome.contract_ref != self.ref:
            raise ValueError("agent outcome contract reference does not match binding")
        if invocation is not None:
            self.validate_invocation(invocation)
            if outcome.invocation_id != invocation.invocation_id:
                raise ValueError("agent outcome invocation id does not match request")
            if outcome.correlation_id != invocation.correlation_id:
                raise ValueError("agent outcome correlation id does not match request")
            if outcome.identity_references != invocation.identity_references:
                raise ValueError("agent outcome identity references do not match request")
        return self.validate_output(outcome.result)


__all__ = ["BoundAgentContract"]
