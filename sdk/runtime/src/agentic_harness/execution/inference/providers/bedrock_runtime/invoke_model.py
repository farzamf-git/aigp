"""Provider-specific Bedrock InvokeModel adapters."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from agentic_harness.execution.inference.invocation.usage import usage_of
from agentic_harness.shared.contracts.inference import (
    InferenceApi,
    InferenceInvocation,
    InferenceResponse,
    InferenceStreamEvent,
)


def _body_of(payload: dict[str, Any]) -> tuple[dict[str, Any], str | bytes | None]:
    raw_body = payload.get("body")
    if isinstance(raw_body, bytes):
        return dict(json.loads(raw_body.decode("utf-8"))), raw_body
    if isinstance(raw_body, str):
        return dict(json.loads(raw_body)), raw_body
    if isinstance(raw_body, dict):
        return dict(raw_body), None
    return dict(payload), None


def _require_provider_output_limit(body: dict[str, Any]) -> None:
    candidates = (
        body.get("max_tokens"),
        body.get("maxTokenCount"),
        body.get("max_gen_len"),
        body.get("max_tokens_to_sample"),
        (body.get("inferenceConfig") or {}).get("maxTokens")
        if isinstance(body.get("inferenceConfig"), dict)
        else None,
    )
    if not any(isinstance(value, int) and value > 0 for value in candidates):
        raise ValueError(
            "invoke_model requires an explicit positive provider-native output-token limit"
        )


def _prepared_payload(invocation: InferenceInvocation) -> dict[str, Any]:
    payload = dict(invocation.payload)
    body, encoded_body = _body_of(payload)
    _require_provider_output_limit(body)
    if "body" not in payload:
        payload = {"body": json.dumps(body)}
    elif encoded_body is None:
        payload["body"] = json.dumps(body)
    payload.setdefault("modelId", invocation.target.model_id)
    return payload


class BedrockInvokeModelInvoker:
    """Invoke one explicitly provider-shaped InvokeModel request."""

    def __init__(self, client: Any | Callable[[InferenceInvocation], Any]) -> None:
        self._client = client

    def invoke(self, invocation: InferenceInvocation) -> InferenceResponse:
        if invocation.target.api is not InferenceApi.INVOKE_MODEL:
            raise ValueError("BedrockInvokeModelInvoker requires api='invoke_model'")
        payload = _prepared_payload(invocation)
        client = self._client if hasattr(self._client, "invoke_model") else self._client(invocation)
        response = client.invoke_model(**payload)
        body = response.get("body")
        if hasattr(body, "read"):
            body = body.read()
        if isinstance(body, bytes):
            body = body.decode("utf-8")
        output = json.loads(body) if isinstance(body, str) else dict(body or {})
        return InferenceResponse(
            target=invocation.target,
            output=output,
            usage=usage_of(output),
            request_id=((response.get("ResponseMetadata") or {}).get("RequestId")),
        )


class BedrockInvokeModelStreamInvoker:
    """Stream one explicitly provider-shaped InvokeModel request."""

    def __init__(self, client: Any | Callable[[InferenceInvocation], Any]) -> None:
        self._client = client

    def stream(self, invocation: InferenceInvocation) -> Iterable[InferenceStreamEvent]:
        if invocation.target.api is not InferenceApi.INVOKE_MODEL_STREAM:
            raise ValueError("BedrockInvokeModelStreamInvoker requires api='invoke_model_stream'")
        payload = _prepared_payload(invocation)
        client = (
            self._client
            if hasattr(self._client, "invoke_model_with_response_stream")
            else self._client(invocation)
        )
        response = client.invoke_model_with_response_stream(**payload)
        for event in response.get("body", ()):
            name = next(iter(event), "unknown")
            value = event.get(name)
            if isinstance(value, dict):
                payload = dict(value)
                chunk = payload.get("bytes")
                if isinstance(chunk, bytes):
                    try:
                        payload["decoded"] = json.loads(chunk.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        payload["decoded_text"] = chunk.decode("utf-8", errors="replace")
                    payload.pop("bytes", None)
            else:
                payload = {"value": value}
            yield InferenceStreamEvent(event_type=name, payload=payload)


__all__ = ["BedrockInvokeModelInvoker", "BedrockInvokeModelStreamInvoker"]
