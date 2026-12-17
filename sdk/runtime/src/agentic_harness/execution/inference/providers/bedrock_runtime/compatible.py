"""Responses, Chat Completions, and Messages adapters for Bedrock Runtime."""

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


class BedrockCompatibleInvoker:
    """Invoke an API-compatible Bedrock Runtime endpoint through an injected SDK."""

    def __init__(self, operations: dict[InferenceApi, Callable[[dict[str, Any]], dict]]) -> None:
        self._operations = dict(operations)

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse:
        operation = self._operations.get(invocation.target.api)
        if operation is None:
            raise ValueError(f"no Bedrock Runtime operation for {invocation.target.api.value}")
        payload, _omitted = normalize_request(invocation.payload, invocation.target)
        require_explicit_output_limit(payload, invocation.target.api)
        payload.setdefault("model", invocation.target.model_id)
        result = operation(payload)
        return InferenceResponse(
            target=invocation.target,
            output=result,
            usage=usage_of(result),
            stop_reason=result.get("stop_reason") or result.get("finish_reason"),
        )


__all__ = ["BedrockCompatibleInvoker"]
