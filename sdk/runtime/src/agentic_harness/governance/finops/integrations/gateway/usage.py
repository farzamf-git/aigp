"""Provider-neutral usage normalization for Gateway inference responses."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass

from agentic_harness.governance.finops.integrations.gateway.events import GatewayResponse


@dataclass(frozen=True, slots=True)
class GatewayUsage:
    """Normalized billable token quantities."""

    model: str | None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_5m_input_tokens: int = 0
    cache_write_1h_input_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_input_tokens
            + self.cache_write_5m_input_tokens
            + self.cache_write_1h_input_tokens
        )

    def quantities(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_input_tokens": self.cache_read_input_tokens,
            "cache_write_5m_input_tokens": self.cache_write_5m_input_tokens,
            "cache_write_1h_input_tokens": self.cache_write_1h_input_tokens,
        }


def normalize_model(value: object) -> str | None:
    if not value:
        return None
    model = str(value)
    if "/" in model:
        model = model.split("/", 1)[1]
    if "." not in model:
        if model.startswith(("gpt-", "o1", "o3", "o4", "o5")):
            model = f"openai.{model}"
        elif model.startswith("claude"):
            model = f"anthropic.{model}"
    return model


def _json_body(response: GatewayResponse) -> dict:
    if isinstance(response.body, Mapping):
        return dict(response.body)
    if not response.body:
        return {}
    try:
        raw = base64.b64decode(str(response.body)).decode("utf-8", errors="replace")
    except ValueError:
        return {}
    is_sse = (
        "event-stream" in response.content_type
        or raw.lstrip().startswith("data:")
        or raw.lstrip().startswith("event:")
    )
    if not is_sse:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}

    merged: dict = {}
    model = None
    for chunk in raw.split("\n\n"):
        data = "\n".join(
            line[5:].lstrip() for line in chunk.splitlines() if line.startswith("data:")
        ).strip()
        if not data or data == "[DONE]":
            continue
        try:
            item = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        response_item = item.get("response")
        if isinstance(response_item, Mapping):
            if response_item.get("usage"):
                merged.update(response_item)
            model = response_item.get("model") or model
        if isinstance(item.get("usage"), Mapping):
            merged.setdefault("usage", {}).update(item["usage"])
        message = item.get("message")
        if isinstance(message, Mapping):
            if isinstance(message.get("usage"), Mapping):
                merged.setdefault("usage", {}).update(message["usage"])
            model = message.get("model") or model
        model = item.get("model") or model
    if model and not merged.get("model"):
        merged["model"] = model
    return merged


def parse_usage(response: GatewayResponse) -> GatewayUsage:
    """Parse Bedrock, OpenAI, or Anthropic usage from JSON or buffered SSE."""

    body = _json_body(response)
    usage = body.get("usage") or body.get("usageMetadata") or {}
    if not isinstance(usage, Mapping):
        usage = {}
    model = normalize_model(body.get("model") or body.get("modelId"))

    if "prompt_tokens" in usage or "completion_tokens" in usage:
        prompt = int(usage.get("prompt_tokens") or 0)
        cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
        return GatewayUsage(
            model=model,
            input_tokens=max(prompt - cached, 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            cache_read_input_tokens=cached,
        )

    cache_creation = usage.get("cache_creation") or {}
    write_5m = int(cache_creation.get("ephemeral_5m_input_tokens") or 0)
    write_1h = int(cache_creation.get("ephemeral_1h_input_tokens") or 0)
    if not (write_5m or write_1h):
        write_5m = int(usage.get("cache_creation_input_tokens") or 0)
    return GatewayUsage(
        model=model,
        input_tokens=int(usage.get("input_tokens") or usage.get("inputTokens") or 0),
        output_tokens=int(usage.get("output_tokens") or usage.get("outputTokens") or 0),
        cache_read_input_tokens=int(
            usage.get("cache_read_input_tokens")
            or usage.get("cacheReadInputTokens")
            or usage.get("cacheReadTokens")
            or 0
        ),
        cache_write_5m_input_tokens=write_5m,
        cache_write_1h_input_tokens=write_1h,
    )


# Bedrock InvokeModel's documented token-count response headers (parse_response lowercases header names).
TOKEN_COUNT_HEADERS = ("x-amzn-bedrock-input-token-count", "x-amzn-bedrock-output-token-count")


def _count(value: object) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    return None


def provider_usage(response: GatewayResponse) -> tuple[GatewayUsage | None, str]:
    """The provider's own token-usage receipt on a model response and where it came from.

    Bedrock's token-count response headers come first; else the body's ``usage`` block (Anthropic InvokeModel
    ``input_tokens``/``output_tokens``, Converse ``inputTokens``/``outputTokens``). Only the provider's response is
    read, never the request. A receipt that is absent, partial or malformed is ``(None, "missing")`` so the caller
    settles at its approved maximum (fail safe).
    """

    headers = response.headers or {}
    counts = [_count(headers.get(name)) for name in TOKEN_COUNT_HEADERS]
    if None not in counts:
        return GatewayUsage(model=None, input_tokens=counts[0], output_tokens=counts[1]), "provider-header"
    usage = _json_body(response).get("usage")
    if not isinstance(usage, Mapping):
        return None, "missing"
    pairs = (("input_tokens", "output_tokens"), ("inputTokens", "outputTokens"))
    names = next((pair for pair in pairs if all(key in usage for key in pair)), None)
    cache = ("cache_read_input_tokens", "cache_creation_input_tokens", "cacheReadInputTokens", "cacheWriteInputTokens")
    values = [_count(usage[key]) for key in names] if names else [None]
    values += [_count(usage[key]) for key in cache if key in usage]
    if None in values:
        return None, "missing"
    return parse_usage(response), "provider-body"
