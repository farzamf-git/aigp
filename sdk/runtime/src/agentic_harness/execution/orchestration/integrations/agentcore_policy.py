"""AgentCore temporal-policy session adapter at orchestration boundaries."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from pydantic import Field

from agentic_harness.execution.orchestration.definitions import (
    OrchestrationPlan,
    Step,
    StepExecutionContext,
)
from agentic_harness.shared.contracts import ImmutableSchema


class AgentCorePolicyRequest(ImmutableSchema):
    """Payload-free authorization request for one graph action."""

    policy_session_ref: str = Field(min_length=1, max_length=512)
    action: str = Field(min_length=1, max_length=512)
    target_ref: str | None = Field(default=None, min_length=1, max_length=512)
    journey_ref: str | None = Field(default=None, min_length=1, max_length=256)
    authority_ref: str = Field(min_length=1, max_length=512)
    authority_version: int = Field(ge=1)
    graph_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class AgentCorePolicyDecision(ImmutableSchema):
    """Normalized native-policy decision without provider payloads."""

    allowed: bool
    decision_ref: str = Field(min_length=1, max_length=512)
    reason_code: str = Field(min_length=1, max_length=128)


@runtime_checkable
class AgentCorePolicyAuthorizer(Protocol):
    def __call__(self, request: AgentCorePolicyRequest) -> AgentCorePolicyDecision: ...


PolicyDecisionObserver = Callable[
    [AgentCorePolicyRequest, AgentCorePolicyDecision],
    None,
]


@dataclass(frozen=True, slots=True)
class AgentCoreTemporalPolicyControl:
    """Fail-closed `policies` control backed by a native policy-session caller."""

    authorizer: AgentCorePolicyAuthorizer
    observer: PolicyDecisionObserver | None = None
    name: str = "policies"

    def validate_plan(self, plan: OrchestrationPlan) -> None:
        if not plan.schema_version.startswith("2."):
            raise ValueError("AgentCore temporal policy requires graph schema v2")

    def before_step(self, step: Step, context: StepExecutionContext | None) -> None:
        if context is None:
            raise PermissionError("AgentCore temporal policy requires execution context")
        missing = [
            name
            for name in (
                "policy_session_ref",
                "authority_ref",
                "authority_version",
                "graph_digest",
            )
            if getattr(context, name) is None
        ]
        if missing:
            raise PermissionError(
                "AgentCore temporal policy context is incomplete: " + ", ".join(missing)
            )
        request = AgentCorePolicyRequest(
            policy_session_ref=context.policy_session_ref or "",
            action=step.authorization_action or step.operation or step.id,
            target_ref=step.target_ref,
            journey_ref=context.journey_id,
            authority_ref=context.authority_ref or "",
            authority_version=context.authority_version or 0,
            graph_digest=context.graph_digest or "",
        )
        decision = self.authorizer(request)
        if self.observer is not None:
            self.observer(request, decision)
        if not decision.allowed:
            raise PermissionError(
                f"AgentCore temporal policy denied action: {decision.reason_code}"
            )

    def after_step(self, step: Step, context: StepExecutionContext | None) -> None:
        del step, context

    def on_failure(
        self,
        step: Step,
        context: StepExecutionContext | None,
        failure_class: str,
    ) -> None:
        del step, context, failure_class


__all__ = [
    "AgentCorePolicyAuthorizer",
    "AgentCorePolicyDecision",
    "AgentCorePolicyRequest",
    "AgentCoreTemporalPolicyControl",
    "PolicyDecisionObserver",
]
