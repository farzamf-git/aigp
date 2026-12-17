"""Invoke one already-selected inference target without routing or fallback."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_harness.execution.inference.capabilities import (
    normalize_request,
    require_explicit_output_limit,
)
from agentic_harness.execution.inference.converse import LlmGuardrail, route_converse
from agentic_harness.execution.inference.evidence import InferenceEvidence
from agentic_harness.shared.contracts import (
    InferenceApi,
    InferenceEndpoint,
    InferenceInvocation,
)


def invoke_selected_converse(
    invocation: InferenceInvocation,
    *,
    bedrock_client: Any = None,
    gateway_invoke: Callable[[dict], dict] | None = None,
    guardrail: LlmGuardrail | None = None,
    on_token_metric: Callable[..., None] | None = None,
    on_event: Callable[..., None] | None = None,
    span: Callable[..., Any] | None = None,
) -> dict:
    """Invoke exactly the endpoint carried by ``invocation.target``.

    Routing, retries, failover, budgets, authorization, and cache policy happen
    before this boundary. This function never changes endpoint and never falls
    back around Gateway.
    """

    target = invocation.target
    if target.api is not InferenceApi.CONVERSE:
        raise ValueError("invoke_selected_converse requires api='converse'")
    payload, _omitted = normalize_request(invocation.payload, target)
    require_explicit_output_limit(payload, target.api)
    payload["modelId"] = target.model_id
    evidence = InferenceEvidence(
        journey_id=invocation.journey_id,
        principal_ref=invocation.principal_ref,
        agent_ref=invocation.agent_ref,
        workload_ref=invocation.workload_ref,
        authority_ref=invocation.authority_ref,
        target_ref=target.target_ref,
    )

    if target.endpoint is InferenceEndpoint.AGENTCORE_GATEWAY:
        if gateway_invoke is None:
            raise ValueError("AgentCore Gateway target requires a gateway invoker")
        return route_converse(
            payload,
            bedrock_client=None,
            model_id=target.model_id,
            gateway_invoke=gateway_invoke,
            allow_direct_fallback=False,
            guardrail=None,
            on_token_metric=on_token_metric,
            on_event=on_event,
            span=span,
            evidence=evidence,
        )
    if target.endpoint is InferenceEndpoint.BEDROCK_RUNTIME:
        if bedrock_client is None:
            raise ValueError("Bedrock Runtime target requires a client")
        return route_converse(
            payload,
            bedrock_client=bedrock_client,
            model_id=target.model_id,
            gateway_invoke=None,
            allow_direct_fallback=False,
            guardrail=guardrail,
            on_token_metric=on_token_metric,
            on_event=on_event,
            span=span,
            evidence=evidence,
        )
    raise ValueError("Converse is not supported on the Bedrock Mantle endpoint")


__all__ = ["invoke_selected_converse"]
