"""Converse/OpenAI translation and identity-aware AgentCore inference transport."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote

from agentic_harness.control_plane.gateway.errors import (
    GatewayError,
    GatewayProtocolError,
    GatewayThrottledError,
    GatewayTransportError,
    InferenceError,
)
from agentic_harness.control_plane.gateway.integrations.agentcore_identity import (
    IdentityProvider,
    RequestSigner,
    TargetAuthorizationMode,
    TargetIdentityPolicy,
    authorize_target,
    propagation_headers,
    resolve_identity,
    sign_gateway_request,
)
from agentic_harness.control_plane.gateway.observability.telemetry import (
    GatewayEvidenceSink,
    correlation_for,
    emit_gateway_evidence,
    gateway_instrumentation,
    gateway_operation,
    journey_for,
)
from agentic_harness.control_plane.gateway.targets.common import (
    InvocationPolicy,
    invocation_envelope,
)
from agentic_harness.control_plane.gateway.targets.inference.definition import (
    InferenceTargetDefinition,
)
from agentic_harness.control_plane.gateway.transport.http import (
    HttpTransport,
    raise_for_gateway_status,
)
from agentic_harness.control_plane.gateway.transport.wire import (
    correlation_headers,
    json_body,
    parse_json_or_sse,
    resolve_journey_id,
)
from agentic_harness.shared.identity import IdentityContext, IdentityService
from agentic_harness.shared.observability import EventDefinition, EventSeverity, Instrumentation

_CHAT_COMPLETIONS_PATH = "/inference/v1/chat/completions"
_ANTHROPIC_MESSAGES_PATH = "/inference/v1/messages"
_OPENAI_RESPONSES_PATH = "/inference/v1/responses"
_BEDROCK_INVOKE_PATH = "/model/{model}/invoke"
_ANTHROPIC_VERSION = "2023-06-01"
_BEDROCK_ANTHROPIC_VERSION = "bedrock-2023-05-31"
# The operation paths an AgentCore Gateway inference target accepts; CreateGatewayTarget rejects any other
# (for example /converse). https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-inference-invokemodel.html
INFERENCE_TARGET_PATHS = (
    "/v1/chat/completions",
    "/v1/responses",
    "/v1/messages",
    _BEDROCK_INVOKE_PATH,
    "/model/{model}/invoke-with-response-stream",
)
_SIGV4_SERVICE = "bedrock-agentcore"
_CACHE_BYPASS_EVENT = EventDefinition(
    name="gateway.inference.prompt_cache.bypassed",
    severity=EventSeverity.INFO,
)

InferenceApi = Literal["chat_completions", "anthropic_messages", "openai_responses", "bedrock_invoke"]


@dataclass(frozen=True)
class _InferenceRoute:
    api: InferenceApi
    cache_requested: bool
    cache_bypass_reason: str | None = None


def inference_url(
    gateway_url: str,
    api: InferenceApi = "chat_completions",
    *,
    model: str | None = None,
) -> str:
    """Compose a supported AgentCore Gateway inference route (``bedrock_invoke`` needs ``model``)."""

    try:
        HttpTransport.require_https(gateway_url)
    except GatewayTransportError as exc:
        raise InferenceError(str(exc)) from exc
    base = gateway_url.rstrip("/")
    if base.endswith("/mcp"):
        base = base[: -len("/mcp")].rstrip("/")
    if api == "bedrock_invoke":
        if not model:
            raise InferenceError("the Bedrock InvokeModel route needs a model ID")
        return f"{base}/inference{_BEDROCK_INVOKE_PATH.format(model=quote(model, safe=''))}"
    path = {
        "anthropic_messages": _ANTHROPIC_MESSAGES_PATH,
        "openai_responses": _OPENAI_RESPONSES_PATH,
    }.get(api, _CHAT_COMPLETIONS_PATH)
    return f"{base}{path}"


def _normalize_model_id(model_id: str) -> str:
    stripped = re.sub(r"-\d{8}-v\d+:\d+$", "", model_id)
    stripped = re.sub(r"-v\d+:\d+$", "", stripped)
    # Bedrock inference profiles use a geographic routing prefix, while the
    # AgentCore Gateway inference connector advertises provider model IDs
    # without that profile prefix (for example
    # ``global.openai.gpt-5.6-luna`` -> ``openai.gpt-5.6-luna``).
    stripped = re.sub(r"^(?:global|us|eu|apac)\.", "", stripped)
    return stripped.replace(":", "-")


def _model_for_gateway(model_id: str, target_prefix: str | None) -> str:
    normalized = _normalize_model_id(model_id)
    return f"{target_prefix}/{normalized}" if target_prefix else normalized


def _bedrock_model_id(model_id: str, target_prefix: str | None) -> str:
    """The Bedrock model ID for InvokeModel: an ARN's resource ID, never stripped of its profile prefix."""

    resource = model_id.rsplit("/", 1)[-1] if model_id.startswith("arn:") else model_id
    return f"{target_prefix}/{resource}" if target_prefix else resource


def _content_blocks(value: Any) -> list[Any]:
    if isinstance(value, str):
        return [{"text": value}]
    return list(value or [])


def _cache_point_requested(kwargs: dict[str, Any]) -> bool:
    for block in _content_blocks(kwargs.get("system")):
        if isinstance(block, dict) and "cachePoint" in block:
            return True
    for message in kwargs.get("messages", []) or []:
        for block in _content_blocks(message.get("content")):
            if isinstance(block, dict) and "cachePoint" in block:
                return True
    return False


def _is_anthropic_model(model_id: str) -> bool:
    normalized = _normalize_model_id(model_id).lower()
    return "anthropic.claude" in normalized or normalized.startswith("claude")


def _is_openai_gpt_56_model(model_id: str) -> bool:
    normalized = _normalize_model_id(model_id).lower()
    return "openai.gpt-5.6-" in normalized or normalized.startswith("gpt-5.6-")


def _openai_cache_bypass_reason(kwargs: dict[str, Any]) -> str | None:
    """Validate Converse markers that map to Bedrock Responses breakpoints."""

    for blocks in [
        _content_blocks(kwargs.get("system")),
        *[_content_blocks(message.get("content")) for message in kwargs.get("messages", []) or []],
    ]:
        previous_was_text = False
        for block in blocks:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                previous_was_text = True
                continue
            if isinstance(block, dict) and "cachePoint" in block:
                cache_point = block.get("cachePoint")
                if not previous_was_text or not isinstance(cache_point, dict):
                    return "invalid_cache_point"
                if cache_point.get("type", "default") != "default":
                    return "unsupported_cache_control"
                # GPT-5.6 Responses exposes one explicit 30-minute TTL. Existing
                # Converse markers omit TTL, so the provider-native value is
                # selected below instead of pretending 5m/1h is preserved.
                if cache_point.get("ttl") not in {None, "30m"}:
                    return "unsupported_cache_control"
                previous_was_text = False
                continue
            return "unsupported_content"
    return None


def _anthropic_cache_bypass_reason(kwargs: dict[str, Any]) -> str | None:
    """Return a bounded reason when native cache semantics cannot be preserved."""

    if not _is_anthropic_model(str(kwargs.get("modelId", ""))):
        return "unsupported_provider"

    for blocks in [
        _content_blocks(kwargs.get("system")),
        *[_content_blocks(message.get("content")) for message in kwargs.get("messages", []) or []],
    ]:
        previous_was_text = False
        for block in blocks:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                previous_was_text = True
                continue
            if isinstance(block, dict) and "cachePoint" in block:
                cache_point = block.get("cachePoint")
                if not previous_was_text or not isinstance(cache_point, dict):
                    return "invalid_cache_point"
                if cache_point.get("type", "default") != "default":
                    return "unsupported_cache_control"
                if cache_point.get("ttl") not in {None, "5m", "1h"}:
                    return "unsupported_cache_control"
                previous_was_text = False
                continue
            # The compatibility Chat Completions adapter historically ignores
            # non-text Converse blocks. Do the same instead of claiming native
            # cache preservation for a shape this adapter cannot translate.
            return "unsupported_content"
    return None


def _select_inference_route(kwargs: dict[str, Any]) -> _InferenceRoute:
    cache_requested = _cache_point_requested(kwargs)
    model_id = str(kwargs.get("modelId", ""))
    if _is_openai_gpt_56_model(model_id):
        if not cache_requested:
            return _InferenceRoute(api="openai_responses", cache_requested=False)
        bypass_reason = _openai_cache_bypass_reason(kwargs)
        return _InferenceRoute(
            api="openai_responses",
            cache_requested=True,
            cache_bypass_reason=bypass_reason,
        )
    # Anthropic models on Bedrock use the native InvokeModel operation, the inference target's path.
    if _is_anthropic_model(model_id):
        if not cache_requested:
            return _InferenceRoute(api="bedrock_invoke", cache_requested=False)
        return _InferenceRoute(
            api="bedrock_invoke",
            cache_requested=True,
            cache_bypass_reason=_anthropic_cache_bypass_reason(kwargs),
        )
    if not cache_requested:
        return _InferenceRoute(api="chat_completions", cache_requested=False)
    return _InferenceRoute(
        api="chat_completions",
        cache_requested=True,
        cache_bypass_reason="unsupported_provider",
    )


def _to_openai_request(kwargs: dict[str, Any], target_prefix: str | None) -> dict[str, Any]:
    model_id = str(kwargs.get("modelId", ""))
    messages: list[dict[str, Any]] = []
    system_text = " ".join(
        block["text"]
        for block in (kwargs.get("system") or [])
        if isinstance(block, dict) and isinstance(block.get("text"), str)
    ).strip()
    if system_text:
        messages.append({"role": "system", "content": system_text})
    for message in kwargs.get("messages", []) or []:
        role = message.get("role", "user")
        parts = message.get("content", [])
        if isinstance(parts, str):
            text = parts
        else:
            text = " ".join(
                part["text"]
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ).strip()
        messages.append({"role": role, "content": text})

    body: dict[str, Any] = {
        "model": _model_for_gateway(model_id, target_prefix),
        "messages": messages,
    }
    inference_config = kwargs.get("inferenceConfig") or {}
    if "maxTokens" in inference_config:
        body["max_tokens"] = inference_config["maxTokens"]
    if "temperature" in inference_config:
        body["temperature"] = inference_config["temperature"]
    return body


def _to_anthropic_content(
    value: Any,
    *,
    enable_prompt_cache: bool = True,
) -> list[dict[str, Any]]:
    """Translate Converse text/cache-point blocks without reordering content."""

    content: list[dict[str, Any]] = []
    for block in _content_blocks(value):
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            content.append({"type": "text", "text": block["text"]})
            continue
        if isinstance(block, dict) and "cachePoint" in block:
            if not content:
                raise GatewayProtocolError("cache point requires a preceding text block")
            if not enable_prompt_cache:
                continue
            cache_point = block.get("cachePoint") or {}
            cache_control: dict[str, str] = {"type": "ephemeral"}
            ttl = cache_point.get("ttl")
            if ttl:
                cache_control["ttl"] = str(ttl)
            content[-1] = {**content[-1], "cache_control": cache_control}
            continue
        raise GatewayProtocolError("Anthropic inference supports text/cache-point blocks only")
    return content


def _to_anthropic_request(
    kwargs: dict[str, Any],
    target_prefix: str | None,
    *,
    enable_prompt_cache: bool = True,
) -> dict[str, Any]:
    """Translate Converse input to the Anthropic Messages-compatible endpoint."""

    model_id = str(kwargs.get("modelId", ""))
    body: dict[str, Any] = {
        "model": _model_for_gateway(model_id, target_prefix),
        "messages": [
            {
                "role": message.get("role", "user"),
                "content": _to_anthropic_content(
                    message.get("content"),
                    enable_prompt_cache=enable_prompt_cache,
                ),
            }
            for message in kwargs.get("messages", []) or []
        ],
    }
    system = _to_anthropic_content(
        kwargs.get("system"),
        enable_prompt_cache=enable_prompt_cache,
    )
    if system:
        body["system"] = system

    inference_config = kwargs.get("inferenceConfig") or {}
    if "maxTokens" in inference_config:
        body["max_tokens"] = inference_config["maxTokens"]
    if "temperature" in inference_config:
        body["temperature"] = inference_config["temperature"]
    if "topP" in inference_config:
        body["top_p"] = inference_config["topP"]
    if "stopSequences" in inference_config:
        body["stop_sequences"] = inference_config["stopSequences"]
    return body


def _to_responses_content(value: Any) -> list[dict[str, Any]]:
    """Translate Converse text/cache markers to explicit Responses breakpoints."""

    content: list[dict[str, Any]] = []
    for block in _content_blocks(value):
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            content.append({"type": "input_text", "text": block["text"]})
            continue
        if isinstance(block, dict) and "cachePoint" in block:
            if not content:
                raise GatewayProtocolError("cache point requires a preceding text block")
            content[-1] = {**content[-1], "prompt_cache_breakpoint": {"mode": "explicit"}}
            continue
        raise GatewayProtocolError("OpenAI Responses supports text/cache-point blocks only")
    return content


def _to_responses_content_without_cache(value: Any) -> list[dict[str, Any]]:
    """Translate text while deliberately omitting unsupported cache markers."""

    content: list[dict[str, Any]] = []
    for block in _content_blocks(value):
        if isinstance(block, dict) and isinstance(block.get("text"), str):
            content.append({"type": "input_text", "text": block["text"]})
            continue
        if isinstance(block, dict) and "cachePoint" in block:
            continue
        raise GatewayProtocolError("OpenAI Responses supports text/cache-point blocks only")
    return content


def _to_openai_responses_request(
    kwargs: dict[str, Any],
    target_prefix: str | None,
    *,
    enable_prompt_cache: bool = True,
) -> dict[str, Any]:
    """Translate Converse input to Bedrock's OpenAI Responses endpoint."""

    model_id = str(kwargs.get("modelId", ""))
    content_converter = (
        _to_responses_content if enable_prompt_cache else _to_responses_content_without_cache
    )
    input_messages: list[dict[str, Any]] = []
    system = content_converter(kwargs.get("system"))
    if system:
        input_messages.append({"type": "message", "role": "developer", "content": system})
    input_messages.extend(
        {
            "type": "message",
            "role": message.get("role", "user"),
            "content": content_converter(message.get("content")),
        }
        for message in kwargs.get("messages", []) or []
    )
    body: dict[str, Any] = {
        "model": _model_for_gateway(model_id, target_prefix),
        "input": input_messages,
    }
    if enable_prompt_cache:
        body["prompt_cache_options"] = {"mode": "explicit", "ttl": "30m"}
    inference_config = kwargs.get("inferenceConfig") or {}
    if "maxTokens" in inference_config:
        body["max_output_tokens"] = inference_config["maxTokens"]
    # GPT-5.6 is exposed through the Bedrock/Mantle Responses API and rejects
    # ``temperature``. Most application traffic reaches this adapter through
    # ``agentic_harness.execution.inference.route_converse``, which already normalizes the same
    # capability, but the Gateway transport is also a public reusable boundary
    # and must remain safe for direct consumers.
    if "temperature" in inference_config and not _is_openai_gpt_56_model(model_id):
        body["temperature"] = inference_config["temperature"]
    return body


_STOP_REASON = {
    "stop": "end_turn",
    "length": "max_tokens",
    "content_filter": "content_filtered",
    "tool_calls": "tool_use",
}


def _usage_value(usage: dict[str, Any], *names: str) -> int:
    for name in names:
        value = usage.get(name)
        if value is not None:
            try:
                return int(value or 0)
            except (TypeError, ValueError):
                return 0
    return 0


def _to_converse_response(openai_response: dict[str, Any]) -> dict[str, Any]:
    choices = openai_response.get("choices") or [{}]
    choice = choices[0] if choices else {}
    text = (choice.get("message") or {}).get("content") or ""
    finish = choice.get("finish_reason") or "stop"
    usage = openai_response.get("usage") or {}
    input_tokens = _usage_value(usage, "prompt_tokens", "input_tokens")
    output_tokens = _usage_value(usage, "completion_tokens", "output_tokens")
    total_tokens = _usage_value(usage, "total_tokens") or input_tokens + output_tokens
    cache_read = _usage_value(usage, "cache_read_input_tokens")
    cache_write = _usage_value(usage, "cache_creation_input_tokens")
    prompt_details = usage.get("prompt_tokens_details") or {}
    if not cache_read and isinstance(prompt_details, dict):
        cache_read = _usage_value(prompt_details, "cached_tokens")
    converse_usage = {
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "totalTokens": total_tokens,
    }
    if cache_read or "cache_read_input_tokens" in usage:
        converse_usage["cacheReadInputTokens"] = cache_read
    if cache_write or "cache_creation_input_tokens" in usage:
        converse_usage["cacheWriteInputTokens"] = cache_write
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": _STOP_REASON.get(finish, "end_turn"),
        "usage": converse_usage,
    }


_ANTHROPIC_STOP_REASON = {
    "end_turn": "end_turn",
    "max_tokens": "max_tokens",
    "stop_sequence": "stop_sequence",
    "tool_use": "tool_use",
}


def _to_converse_response_from_anthropic(
    anthropic_response: dict[str, Any],
) -> dict[str, Any]:
    content = [
        {"text": block.get("text", "")}
        for block in anthropic_response.get("content", []) or []
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    if not content:
        content = [{"text": ""}]

    usage = anthropic_response.get("usage") or {}
    input_tokens = _usage_value(usage, "input_tokens")
    output_tokens = _usage_value(usage, "output_tokens")
    cache_read = _usage_value(usage, "cache_read_input_tokens")
    cache_write = _usage_value(usage, "cache_creation_input_tokens")
    total_tokens = input_tokens + output_tokens
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": _ANTHROPIC_STOP_REASON.get(
            anthropic_response.get("stop_reason") or "end_turn",
            "end_turn",
        ),
        "usage": {
            "inputTokens": input_tokens,
            "outputTokens": output_tokens,
            "totalTokens": total_tokens,
            "cacheReadInputTokens": cache_read,
            "cacheWriteInputTokens": cache_write,
        },
    }


def _to_converse_response_from_responses(
    responses_response: dict[str, Any],
) -> dict[str, Any]:
    """Normalize OpenAI Responses output and prompt-cache telemetry."""

    content: list[dict[str, str]] = []
    for output in responses_response.get("output", []) or []:
        if not isinstance(output, dict) or output.get("type") != "message":
            continue
        for block in output.get("content", []) or []:
            if isinstance(block, dict) and block.get("type") == "output_text":
                content.append({"text": str(block.get("text", ""))})
    if not content:
        content = [{"text": str(responses_response.get("output_text", ""))}]

    usage = responses_response.get("usage") or {}
    input_tokens = _usage_value(usage, "input_tokens")
    output_tokens = _usage_value(usage, "output_tokens")
    total_tokens = _usage_value(usage, "total_tokens") or input_tokens + output_tokens
    details = usage.get("input_tokens_details") or {}
    cache_read = _usage_value(details, "cached_tokens") if isinstance(details, dict) else 0
    cache_write = _usage_value(details, "cache_write_tokens") if isinstance(details, dict) else 0
    incomplete = responses_response.get("incomplete_details") or {}
    stop_reason = (
        "max_tokens"
        if isinstance(incomplete, dict) and incomplete.get("reason") == "max_output_tokens"
        else "end_turn"
    )
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop_reason,
        "usage": {
            "inputTokens": input_tokens,
            "outputTokens": output_tokens,
            "totalTokens": total_tokens,
            "cacheReadInputTokens": cache_read,
            "cacheWriteInputTokens": cache_write,
        },
    }


def _record_cache_bypass(
    instrumentation_instance: Instrumentation | None,
    reason: str,
) -> None:
    """Emit a low-cardinality event without model, prompt, identity, or job data."""

    try:
        obs = instrumentation_instance or gateway_instrumentation()
        obs.event(
            _CACHE_BYPASS_EVENT,
            attributes={
                "reason": reason,
                "api": "chat_completions",
            },
        )
    except Exception:  # noqa: BLE001 - telemetry must never break inference.
        return


def _default_definition(
    model_id: str,
    timeout: float,
    authorization_mode: TargetAuthorizationMode,
) -> InferenceTargetDefinition:
    return InferenceTargetDefinition(
        name="gateway-inference",
        model_id=model_id,
        identity=TargetIdentityPolicy(
            authorization_mode=authorization_mode,
            action="gateway:inference/invoke",
            resource_type="Model",
        ),
        invocation=InvocationPolicy(
            timeout_seconds=timeout,
            side_effecting=False,
            idempotent=False,
        ),
    )


def converse_via_gateway(
    gateway_url: str,
    kwargs: dict[str, Any],
    region: str,
    *,
    target_prefix: str | None = None,
    timeout: float = 120.0,
    journey_id: str | None = None,
    application_job_id: str | None = None,
    target_definition: InferenceTargetDefinition | None = None,
    identity_service: IdentityService | None = None,
    identity: IdentityContext | None = None,
    identity_provider: IdentityProvider | None = None,
    signer: RequestSigner | None = None,
    transport: HttpTransport | None = None,
    instrumentation: Instrumentation | None = None,
    evidence_sink: GatewayEvidenceSink | None = None,
    request_headers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Invoke the inference connector with contract, identity, and trace enforcement."""

    model_id = str(kwargs.get("modelId", ""))
    definition = target_definition or _default_definition(
        model_id,
        timeout,
        (
            TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
            if identity_service is not None
            else TargetAuthorizationMode.AGENTCORE_NATIVE
        ),
    )
    configured_headers = {str(key): str(value) for key, value in (request_headers or {}).items()}
    for key, value in configured_headers.items():
        try:
            encoded = value.encode("ascii", errors="strict")
        except UnicodeEncodeError as exc:
            raise GatewayProtocolError(
                f"inference request header {key!r} must contain printable ASCII only"
            ) from exc
        if len(encoded) > 4096:
            raise GatewayProtocolError(
                f"inference request header {key!r} exceeds AgentCore's 4 KB limit"
            )
        if any(byte < 32 or byte > 126 for byte in encoded):
            raise GatewayProtocolError(
                f"inference request header {key!r} must contain printable ASCII only"
            )
    allowed_headers = {header.lower() for header in definition.allowed_request_headers}
    unapproved_headers = sorted(
        key for key in configured_headers if key.lower() not in allowed_headers
    )
    if unapproved_headers:
        raise GatewayProtocolError(
            "inference request headers are not declared by the target: "
            + ", ".join(unapproved_headers)
        )
    resolved_identity = resolve_identity(identity, identity_provider)
    resolved_journey_id = resolve_journey_id(journey_id, application_job_id)
    with journey_for(resolved_journey_id) as journey:
        emit_gateway_evidence(
            evidence_sink,
            "gateway.target.selected",
            definition=definition,
            identity=resolved_identity,
            journey=journey,
            attributes={"gateway.operation": "inference.invoke"},
        )
        try:
            decision = authorize_target(
                definition,
                identity_service=identity_service,
                identity=resolved_identity,
                resource_id=model_id or definition.name,
            )
        except Exception as exc:
            emit_gateway_evidence(
                evidence_sink,
                "authorization.denied",
                definition=definition,
                identity=resolved_identity,
                journey=journey,
                outcome="denied",
                decision_effect="deny",
                identity_overrides={
                    "decision_ref": getattr(exc, "decision_id", None),
                    "policy_mode": definition.identity.authorization_mode.value,
                },
            )
            raise
        emit_gateway_evidence(
            evidence_sink,
            "authorization.allowed",
            definition=definition,
            identity=resolved_identity,
            journey=journey,
            outcome="allowed",
            decision_effect="allow",
            identity_overrides={
                "decision_ref": getattr(decision, "decision_id", None),
                "policy_mode": definition.identity.authorization_mode.value,
            },
        )
        if propagation_headers(definition, resolved_identity):
            emit_gateway_evidence(
                evidence_sink,
                "identity.delegation.created",
                definition=definition,
                identity=resolved_identity,
                journey=journey,
                outcome="prepared",
                identity_overrides={
                    "decision_ref": getattr(decision, "decision_id", None),
                },
            )
    envelope = invocation_envelope(
        definition,
        kwargs,
        correlation_id=resolved_journey_id,
    )
    route = _select_inference_route(envelope.payload)
    request_model = None
    if route.api in {"anthropic_messages", "bedrock_invoke"}:
        request_body = _to_anthropic_request(
            envelope.payload,
            target_prefix,
            enable_prompt_cache=(route.cache_requested and route.cache_bypass_reason is None),
        )
        if route.api == "bedrock_invoke":
            # InvokeModel carries the model in the path and the Bedrock Anthropic version in the body.
            request_model = _bedrock_model_id(str(envelope.payload.get("modelId", "")), target_prefix)
            request_body.pop("model")
            request_body = {"anthropic_version": _BEDROCK_ANTHROPIC_VERSION, **request_body}
    elif route.api == "openai_responses":
        request_body = _to_openai_responses_request(
            envelope.payload,
            target_prefix,
            enable_prompt_cache=(route.cache_requested and route.cache_bypass_reason is None),
        )
    else:
        request_body = _to_openai_request(envelope.payload, target_prefix)
    # Converse requestMetadata reaches the invocation log's top-level requestMetadata; InvokeModel takes it only as
    # this header (https://docs.aws.amazon.com/bedrock/latest/userguide/cost-mgmt-request-metadata.html). No other
    # route documents a carrier, so they refuse it rather than drop it.
    request_metadata = envelope.payload.get("requestMetadata")
    if request_metadata is not None and route.api != "bedrock_invoke":
        raise GatewayProtocolError(
            f"requestMetadata has no carrier on the {route.api} route; only InvokeModel forwards it"
        )
    body = json_body(request_body)
    url = inference_url(gateway_url, route.api, model=request_model)
    policy = definition.invocation
    http = transport or HttpTransport()
    obs = instrumentation or gateway_instrumentation()

    try:
        with journey_for(resolved_journey_id):
            with (
                correlation_for(resolved_journey_id),
                gateway_operation(
                    instrumentation_instance=obs,
                    operation="inference.invoke",
                    definition=definition,
                    endpoint=url,
                    identity=resolved_identity,
                    attributes={
                        "gen_ai.request.model": request_model or request_body.get("model", ""),
                        "gen_ai.request.api": route.api,
                        "gen_ai.prompt_cache.requested": route.cache_requested,
                        "gen_ai.prompt_cache.supported": (
                            route.cache_requested and route.cache_bypass_reason is None
                        ),
                    },
                ),
            ):
                if route.cache_bypass_reason:
                    _record_cache_bypass(obs, route.cache_bypass_reason)
                base_headers = {
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    **propagation_headers(definition, resolved_identity),
                    **configured_headers,
                }
                if route.api == "anthropic_messages":
                    base_headers["anthropic-version"] = _ANTHROPIC_VERSION
                if request_metadata is not None:
                    base_headers["X-Amzn-Bedrock-Request-Metadata"] = json.dumps(
                        request_metadata, separators=(",", ":")
                    )
                traced_headers = correlation_headers(
                    base_headers=base_headers,
                    journey_id=journey_id,
                    application_job_id=application_job_id,
                )
                headers = sign_gateway_request(
                    signer=signer,
                    method="POST",
                    url=url,
                    body=body,
                    region=region,
                    headers=traced_headers,
                )
                response = http.post(
                    url=url,
                    body=body,
                    headers=headers,
                    timeout=policy.timeout_seconds,
                    max_request_bytes=policy.max_request_bytes,
                    max_response_bytes=policy.max_response_bytes,
                )
                raise_for_gateway_status(
                    response,
                    "gateway inference failed",
                    error_type=InferenceError,
                )
                value = parse_json_or_sse(
                    response.headers.get("content-type", ""),
                    response.text,
                )
                if not isinstance(value, dict):
                    raise GatewayProtocolError("gateway inference response must be an object")
                if route.api in {"anthropic_messages", "bedrock_invoke"}:
                    return _to_converse_response_from_anthropic(value)
                if route.api == "openai_responses":
                    return _to_converse_response_from_responses(value)
                return _to_converse_response(value)
    except (InferenceError, GatewayThrottledError):
        raise
    except GatewayError as exc:
        raise InferenceError(str(exc)) from exc


def _sigv4_headers(url: str, body: bytes, region: str) -> dict[str, str]:
    """Compatibility signer used by older tests and callers."""

    return sign_gateway_request(
        signer=None,
        method="POST",
        url=url,
        body=body,
        region=region,
        headers={"Content-Type": "application/json"},
    )


# Supported adapter-level conversion APIs. The internal names remain aliases
# for one compatibility cycle, while applications depend on this explicit
# public surface instead of underscore-prefixed implementation details.
normalize_model_id = _normalize_model_id
gateway_model_id = _model_for_gateway
select_inference_route = _select_inference_route
openai_chat_request = _to_openai_request
anthropic_messages_request = _to_anthropic_request
openai_responses_request = _to_openai_responses_request
converse_response_from_openai = _to_converse_response
converse_response_from_anthropic = _to_converse_response_from_anthropic
converse_response_from_responses = _to_converse_response_from_responses
gateway_sigv4_headers = _sigv4_headers


__all__ = [
    "INFERENCE_TARGET_PATHS",
    "InferenceError",
    "anthropic_messages_request",
    "converse_response_from_anthropic",
    "converse_response_from_openai",
    "converse_response_from_responses",
    "converse_via_gateway",
    "gateway_model_id",
    "gateway_sigv4_headers",
    "inference_url",
    "normalize_model_id",
    "openai_chat_request",
    "openai_responses_request",
    "select_inference_route",
    "_normalize_model_id",
    "_model_for_gateway",
    "_select_inference_route",
    "_to_anthropic_request",
    "_to_openai_request",
    "_to_openai_responses_request",
    "_to_converse_response",
    "_to_converse_response_from_anthropic",
    "_to_converse_response_from_responses",
    "_sigv4_headers",
]
