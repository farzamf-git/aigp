"""AgentCore Gateway adapter implementing the shared inference port."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agentic_harness.execution.inference.capabilities import (
    normalize_request,
    require_explicit_output_limit,
)
from agentic_harness.execution.inference.invocation.usage import usage_of
from agentic_harness.shared.contracts.inference import (
    InferenceApi,
    InferenceInvocation,
    InferenceResponse,
)


class GatewayInferenceInvoker:
    """Delegate one selected inference target to the Gateway-owned transport."""

    def __init__(
        self,
        converse: Callable[[InferenceInvocation, dict[str, Any]], dict[str, Any]],
        *,
        native: Callable[[InferenceInvocation, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self._converse = converse
        self._native = native

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse:
        payload, _omitted = normalize_request(invocation.payload, invocation.target)
        require_explicit_output_limit(payload, invocation.target.api)
        if invocation.target.api is InferenceApi.CONVERSE:
            result = self._converse(invocation, payload)
        elif self._native is not None:
            result = self._native(invocation, payload)
        else:
            raise ValueError(
                f"Gateway native adapter is not configured for {invocation.target.api.value}"
            )
        return InferenceResponse(
            target=invocation.target,
            output=result,
            usage=usage_of(result),
            stop_reason=result.get("stopReason")
            or result.get("stop_reason")
            or result.get("finish_reason"),
        )


__all__ = ["GatewayInferenceInvoker"]
