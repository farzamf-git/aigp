"""Model-capability normalization at the reusable inference boundary."""

from __future__ import annotations

from agentic_harness.execution.inference import route_converse


class _FakeBedrock:
    def __init__(self) -> None:
        self.kwargs: dict = {}

    def converse(self, **kwargs):
        self.kwargs = kwargs
        return {"output": {"message": {"content": [{"text": "ok"}]}}}


def _request(model_id: str) -> dict:
    return {
        "modelId": model_id,
        "messages": [{"role": "user", "content": [{"text": "hello"}]}],
        "inferenceConfig": {"maxTokens": 128, "temperature": 0.0},
    }


def test_gpt_56_omits_temperature_for_gateway_without_mutating_caller():
    request = _request("global.openai.gpt-5.6-luna")
    captured: dict = {}
    events: list[tuple[str, dict]] = []

    def gateway_invoke(kwargs):
        captured.update(kwargs)
        return {"output": {"message": {"content": [{"text": "ok"}]}}}

    route_converse(
        request,
        bedrock_client=_FakeBedrock(),
        model_id=request["modelId"],
        gateway_invoke=gateway_invoke,
        on_event=lambda name, **fields: events.append((name, fields)),
        on_token_metric=lambda *_args, **_kwargs: None,
    )

    assert captured["inferenceConfig"] == {"maxTokens": 128}
    assert request["inferenceConfig"] == {"maxTokens": 128, "temperature": 0.0}
    assert (
        "llm_parameter_omitted",
        {
            "model": "global.openai.gpt-5.6-luna",
            "parameter": "temperature",
            "reason": "unsupported_by_model",
        },
    ) in events


def test_gpt_56_omits_temperature_for_direct_bedrock():
    request = _request("openai.gpt-5.6-sol")
    bedrock = _FakeBedrock()

    route_converse(
        request,
        bedrock_client=bedrock,
        model_id=request["modelId"],
        on_event=lambda *_args, **_kwargs: None,
        on_token_metric=lambda *_args, **_kwargs: None,
    )

    assert bedrock.kwargs["inferenceConfig"] == {"maxTokens": 128}
    assert request["inferenceConfig"]["temperature"] == 0.0


def test_gpt_56_direct_bedrock_does_not_add_absent_system_parameter():
    request = _request("global.openai.gpt-5.6-luna")
    bedrock = _FakeBedrock()

    route_converse(
        request,
        bedrock_client=bedrock,
        model_id=request["modelId"],
        on_event=lambda *_args, **_kwargs: None,
        on_token_metric=lambda *_args, **_kwargs: None,
    )

    assert "system" not in bedrock.kwargs


def test_other_model_families_preserve_temperature():
    request = _request("global.anthropic.claude-sonnet-4-6")
    captured: dict = {}

    route_converse(
        request,
        bedrock_client=_FakeBedrock(),
        model_id=request["modelId"],
        gateway_invoke=lambda kwargs: captured.update(kwargs) or {"usage": {}},
        on_event=lambda *_args, **_kwargs: None,
        on_token_metric=lambda *_args, **_kwargs: None,
    )

    assert captured["inferenceConfig"]["temperature"] == 0.0
