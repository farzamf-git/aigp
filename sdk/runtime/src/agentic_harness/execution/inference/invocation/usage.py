"""Provider-normalized inference usage extraction."""

from __future__ import annotations

from typing import Any

from agentic_harness.shared.contracts.inference import InferenceUsage


def usage_of(result: dict[str, Any] | None) -> InferenceUsage:
    """Extract Bedrock- or OpenAI-shaped token usage without raising."""

    usage = (result or {}).get("usage") or {}

    def integer(*names: str) -> int:
        for name in names:
            value = usage.get(name)
            if value is not None:
                try:
                    return max(0, int(value))
                except (TypeError, ValueError):
                    return 0
        return 0

    input_tokens = integer("inputTokens", "input_tokens", "prompt_tokens")
    output_tokens = integer("outputTokens", "output_tokens", "completion_tokens")
    total_tokens = integer("totalTokens", "total_tokens") or input_tokens + output_tokens
    return InferenceUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cache_read_input_tokens=integer(
            "cacheReadInputTokens",
            "cache_read_input_tokens",
            "cached_tokens",
        ),
        cache_write_input_tokens=integer(
            "cacheWriteInputTokens",
            "cache_write_input_tokens",
        ),
    )


__all__ = ["usage_of"]
