"""Single model/API capability catalog consumed by invocation integrations."""

from __future__ import annotations

import fnmatch

from agentic_harness.shared.contracts.inference import (
    InferenceApi,
    InferenceCapabilities,
    InferenceEndpoint,
)

_ALL_RUNTIME_APIS = frozenset(
    {
        InferenceApi.CONVERSE,
        InferenceApi.CONVERSE_STREAM,
        InferenceApi.INVOKE_MODEL,
        InferenceApi.INVOKE_MODEL_STREAM,
        InferenceApi.RESPONSES,
        InferenceApi.CHAT_COMPLETIONS,
        InferenceApi.MESSAGES,
    }
)
_COMPATIBLE_APIS = frozenset(
    {
        InferenceApi.RESPONSES,
        InferenceApi.CHAT_COMPLETIONS,
        InferenceApi.MESSAGES,
    }
)

_CATALOG: tuple[InferenceCapabilities, ...] = (
    InferenceCapabilities(
        model_pattern="*openai.gpt-5.6-*",
        endpoint=InferenceEndpoint.BEDROCK_RUNTIME,
        apis=frozenset(
            {
                InferenceApi.CONVERSE,
                InferenceApi.CONVERSE_STREAM,
                InferenceApi.RESPONSES,
                InferenceApi.CHAT_COMPLETIONS,
            }
        ),
        unsupported_parameters=frozenset({"temperature"}),
        prompt_cache=True,
        structured_output=True,
        streaming=True,
    ),
    InferenceCapabilities(
        model_pattern="*openai.gpt-5.6-*",
        endpoint=InferenceEndpoint.BEDROCK_MANTLE,
        apis=frozenset({InferenceApi.RESPONSES, InferenceApi.CHAT_COMPLETIONS}),
        unsupported_parameters=frozenset({"temperature"}),
        prompt_cache=True,
        structured_output=True,
        streaming=True,
    ),
    InferenceCapabilities(
        model_pattern="*openai.gpt-5.6-*",
        endpoint=InferenceEndpoint.AGENTCORE_GATEWAY,
        apis=frozenset(
            {
                InferenceApi.CONVERSE,
                InferenceApi.RESPONSES,
                InferenceApi.CHAT_COMPLETIONS,
            }
        ),
        unsupported_parameters=frozenset({"temperature"}),
        prompt_cache=True,
        structured_output=True,
        streaming=True,
    ),
)


def model_capabilities(
    model_id: str,
    endpoint: InferenceEndpoint,
) -> InferenceCapabilities:
    """Resolve capabilities without contacting a provider."""

    normalized = model_id.lower()
    for capability in _CATALOG:
        if capability.endpoint is endpoint and fnmatch.fnmatch(
            normalized, capability.model_pattern
        ):
            return capability
    apis = _ALL_RUNTIME_APIS if endpoint is InferenceEndpoint.BEDROCK_RUNTIME else _COMPATIBLE_APIS
    if endpoint is InferenceEndpoint.AGENTCORE_GATEWAY:
        apis = frozenset({InferenceApi.CONVERSE, *_COMPATIBLE_APIS})
    return InferenceCapabilities(
        model_pattern="*",
        endpoint=endpoint,
        apis=apis,
        prompt_cache=endpoint is not InferenceEndpoint.BEDROCK_MANTLE,
        structured_output=endpoint is not InferenceEndpoint.BEDROCK_MANTLE,
        streaming=True,
    )


def require_supported_api(
    model_id: str,
    endpoint: InferenceEndpoint,
    api: InferenceApi,
) -> InferenceCapabilities:
    """Fail closed when a selected target declares an unsupported API."""

    capability = model_capabilities(model_id, endpoint)
    if api not in capability.apis:
        raise ValueError(f"{model_id!r} does not support {api.value!r} on {endpoint.value!r}")
    return capability


__all__ = ["model_capabilities", "require_supported_api"]
