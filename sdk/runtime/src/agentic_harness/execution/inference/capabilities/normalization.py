"""Capability-aware request normalization."""

from __future__ import annotations

from typing import Any

from agentic_harness.execution.inference.capabilities.catalog import require_supported_api
from agentic_harness.shared.contracts.inference import InferenceApi, InferenceTarget


def normalize_request(
    payload: dict[str, Any],
    target: InferenceTarget,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Normalize only catalog-proven incompatibilities without mutating input."""

    capability = require_supported_api(target.model_id, target.endpoint, target.api)
    prepared = dict(payload)
    omitted: list[str] = []
    if target.api in {InferenceApi.CONVERSE, InferenceApi.CONVERSE_STREAM}:
        inference_config = payload.get("inferenceConfig")
        if isinstance(inference_config, dict):
            normalized_config = dict(inference_config)
            for parameter in capability.unsupported_parameters:
                if parameter in normalized_config:
                    normalized_config.pop(parameter)
                    omitted.append(parameter)
            prepared["inferenceConfig"] = normalized_config
    else:
        for parameter in capability.unsupported_parameters:
            if parameter in prepared:
                prepared.pop(parameter)
                omitted.append(parameter)
    return prepared, tuple(sorted(omitted))


def require_explicit_output_limit(payload: dict[str, Any], api: InferenceApi) -> None:
    """Reject an invocation that would reserve an implicit provider maximum."""

    if api in {InferenceApi.CONVERSE, InferenceApi.CONVERSE_STREAM}:
        value = (payload.get("inferenceConfig") or {}).get("maxTokens")
    elif api in {InferenceApi.RESPONSES, InferenceApi.CHAT_COMPLETIONS}:
        value = payload.get("max_output_tokens") or payload.get("max_tokens")
    elif api is InferenceApi.MESSAGES:
        value = payload.get("max_tokens")
    else:
        # InvokeModel payloads are provider-specific; their adapter validates the
        # provider-native limit before dispatch.
        return
    if not isinstance(value, int) or value < 1:
        raise ValueError(f"{api.value} requires an explicit positive output-token limit")


__all__ = ["normalize_request", "require_explicit_output_limit"]
