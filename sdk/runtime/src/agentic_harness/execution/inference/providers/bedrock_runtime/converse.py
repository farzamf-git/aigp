"""Bedrock Runtime Converse and ConverseStream adapters."""

from __future__ import annotations

from collections.abc import Callable, Iterable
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
    InferenceStreamEvent,
)


class BedrockConverseInvoker:
    """Invoke one selected Bedrock Runtime Converse target."""

    def __init__(
        self,
        client: Any | Callable[[InferenceInvocation], Any],
        *,
        require_output_limit: bool = True,
    ) -> None:
        self._client = client
        self._require_output_limit = require_output_limit

    def _resolve_client(self, invocation: InferenceInvocation) -> Any:
        if hasattr(self._client, "converse"):
            return self._client
        return self._client(invocation)

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse:
        if invocation.target.api is not InferenceApi.CONVERSE:
            raise ValueError("BedrockConverseInvoker requires api='converse'")
        payload, _omitted = normalize_request(invocation.payload, invocation.target)
        if self._require_output_limit:
            require_explicit_output_limit(payload, invocation.target.api)
        payload["modelId"] = invocation.target.model_id
        result = self._resolve_client(invocation).converse(**payload)
        return InferenceResponse(
            target=invocation.target,
            output=result,
            usage=usage_of(result),
            stop_reason=result.get("stopReason"),
            request_id=((result.get("ResponseMetadata") or {}).get("RequestId")),
        )


class BedrockConverseStreamInvoker:
    """Stream one selected Bedrock Runtime Converse target."""

    def __init__(self, client: Any | Callable[[InferenceInvocation], Any]) -> None:
        self._client = client

    def stream(self, invocation: InferenceInvocation) -> Iterable[InferenceStreamEvent]:
        if invocation.target.api is not InferenceApi.CONVERSE_STREAM:
            raise ValueError("BedrockConverseStreamInvoker requires api='converse_stream'")
        payload, _omitted = normalize_request(invocation.payload, invocation.target)
        require_explicit_output_limit(payload, invocation.target.api)
        payload["modelId"] = invocation.target.model_id
        client = (
            self._client if hasattr(self._client, "converse_stream") else self._client(invocation)
        )
        response = client.converse_stream(**payload)
        for event in response["stream"]:
            name = next(iter(event), "unknown")
            value = event.get(name)
            yield InferenceStreamEvent(
                event_type=name,
                payload=value if isinstance(value, dict) else {"value": value},
                usage=usage_of(value) if name == "metadata" and isinstance(value, dict) else None,
            )


__all__ = ["BedrockConverseInvoker", "BedrockConverseStreamInvoker"]
