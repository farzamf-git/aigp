"""Ownership and fail-closed tests for exact-target inference."""

from __future__ import annotations

import json

import pytest

from agentic_harness.execution.inference import (
    BedrockInvokeModelInvoker,
    BedrockInvokeModelStreamInvoker,
    BedrockMantleInvoker,
    InferenceDispatcher,
    invoke_selected_converse,
    normalize_request,
)
from agentic_harness.execution.inference.testing import RecordingInferenceInvoker
from agentic_harness.shared.contracts import (
    InferenceApi,
    InferenceEndpoint,
    InferenceInvocation,
    InferenceTarget,
)
from agentic_harness_testing.aws_shapes import shaped


def _target(
    *,
    endpoint: InferenceEndpoint = InferenceEndpoint.BEDROCK_RUNTIME,
    api: InferenceApi = InferenceApi.CONVERSE,
) -> InferenceTarget:
    return InferenceTarget(
        target_ref="route-target:test@v1",
        endpoint=endpoint,
        api=api,
        model_id="global.anthropic.claude-haiku-4-5-20251001-v1:0",
        region="us-east-1",
        gateway_target_ref=(
            "gateway-target:test@v1" if endpoint is InferenceEndpoint.AGENTCORE_GATEWAY else None
        ),
    )


def test_dispatcher_uses_only_selected_endpoint() -> None:
    runtime = RecordingInferenceInvoker({"usage": {"inputTokens": 2, "outputTokens": 3}})
    gateway = RecordingInferenceInvoker()
    invocation = InferenceInvocation(target=_target(), payload={})

    response = InferenceDispatcher(
        {
            InferenceEndpoint.BEDROCK_RUNTIME: runtime,
            InferenceEndpoint.AGENTCORE_GATEWAY: gateway,
        }
    ).invoke(invocation)

    assert response.usage.total_tokens == 5
    assert runtime.invocations == [invocation]
    assert gateway.invocations == []


def test_gateway_target_cannot_fall_back_to_bedrock() -> None:
    direct_calls = 0

    class Direct:
        def converse(self, **_kwargs):
            nonlocal direct_calls
            direct_calls += 1
            return {"output": {}}

    invocation = InferenceInvocation(
        target=_target(endpoint=InferenceEndpoint.AGENTCORE_GATEWAY),
        payload={"messages": [], "inferenceConfig": {"maxTokens": 32}},
    )

    with pytest.raises(RuntimeError, match="gateway unavailable"):
        invoke_selected_converse(
            invocation,
            bedrock_client=Direct(),
            gateway_invoke=lambda _payload: (_ for _ in ()).throw(
                RuntimeError("gateway unavailable")
            ),
        )
    assert direct_calls == 0


def test_direct_target_invokes_runtime_with_explicit_model() -> None:
    captured = {}

    class Runtime:
        def converse(self, **kwargs):
            captured.update(kwargs)
            return {
                "output": {"message": {"content": [{"text": "ok"}]}},
                "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            }

    result = invoke_selected_converse(
        InferenceInvocation(
            target=_target(),
            payload={"messages": [], "inferenceConfig": {"maxTokens": 32}},
        ),
        bedrock_client=Runtime(),
    )

    assert captured["modelId"] == _target().model_id
    assert result["usage"]["totalTokens"] == 2


def test_direct_target_rejects_implicit_provider_maximum() -> None:
    with pytest.raises(ValueError, match="explicit positive output-token"):
        invoke_selected_converse(
            InferenceInvocation(target=_target(), payload={"messages": []}),
            bedrock_client=object(),
        )


def test_gpt_capability_normalization_is_copy_on_write() -> None:
    target = _target().model_copy(update={"model_id": "global.openai.gpt-5.6-luna"})
    original = {"inferenceConfig": {"maxTokens": 32, "temperature": 0.2}}

    prepared, omitted = normalize_request(original, target)

    assert omitted == ("temperature",)
    assert "temperature" not in prepared["inferenceConfig"]
    assert original["inferenceConfig"]["temperature"] == 0.2


def test_mantle_adapter_uses_explicit_compatible_api() -> None:
    captured = {}
    invoker = BedrockMantleInvoker(
        {InferenceApi.RESPONSES: lambda payload: captured.update(payload) or {"usage": {}}}
    )
    target = _target(
        endpoint=InferenceEndpoint.BEDROCK_MANTLE,
        api=InferenceApi.RESPONSES,
    )

    invoker.invoke(
        InferenceInvocation(
            target=target,
            payload={"input": "hello", "max_output_tokens": 16},
        )
    )

    assert captured["model"] == target.model_id
    assert captured["max_output_tokens"] == 16


def test_invoke_model_requires_provider_native_output_limit() -> None:
    target = _target(api=InferenceApi.INVOKE_MODEL)

    with pytest.raises(ValueError, match="provider-native output-token limit"):
        BedrockInvokeModelInvoker(object()).invoke(
            InferenceInvocation(target=target, payload={"body": {"prompt": "hello"}})
        )


def test_invoke_model_stream_decodes_provider_chunk_without_leaking_bytes() -> None:
    captured = {}

    @shaped("bedrock-runtime")
    class Runtime:
        def invoke_model_with_response_stream(self, **kwargs):
            captured.update(kwargs)
            return {"body": [{"chunk": {"bytes": b'{"completion":"ok"}'}}]}

    target = _target(api=InferenceApi.INVOKE_MODEL_STREAM)
    events = list(
        BedrockInvokeModelStreamInvoker(Runtime()).stream(
            InferenceInvocation(
                target=target,
                payload={"body": {"prompt": "hello", "max_tokens": 16}},
            )
        )
    )

    assert json.loads(captured["body"])["max_tokens"] == 16
    assert captured["modelId"] == target.model_id
    assert events[0].event_type == "chunk"
    assert events[0].payload["decoded"] == {"completion": "ok"}
