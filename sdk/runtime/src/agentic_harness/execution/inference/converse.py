"""The model-invocation engine: direct Bedrock Converse + gateway routing.

``route_converse`` is the single place that decides how a model call is routed
(through a gateway inference connector vs directly to Bedrock), applies a native
guardrail on the direct path, surfaces a guardrail intervention as a first-class
outcome, and meters token usage. It knows nothing about an application's config,
identity, memory, or the concrete gateway transport — every one of those is an
**injected seam**:

- ``gateway_invoke``: ``(converse_kwargs) -> result`` or ``None``. When provided,
  the call is attempted through the gateway; on :class:`GatewayInferenceError` it
  falls back to a direct Bedrock call (unless ``allow_direct_fallback`` is False).
- ``bedrock_client``: the ``bedrock-runtime`` client for the direct call.
- ``guardrail``: an optional :class:`LlmGuardrail` (config block + intervention
  detection) applied on the direct path only — a gateway route that translates to
  another API cannot carry a Converse ``guardrailConfig``.
- ``on_token_metric``: ``(result, *, model, route) -> None`` best-effort meter.
- ``on_event`` / ``span``: optional observability hooks (route/model tagging).

This keeps the engine reusable: an application supplies where the gateway lives,
which guardrail to bind, how to observe, and where the region/model come from,
while this module owns the routing + fallback + intervention control flow.

``GuardrailIntervention`` is re-exported from ``agentic_harness.governance.guardrails`` so the whole
platform shares one exception identity for a blocked/masked model call.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from typing import Any, Protocol

from agentic_harness.execution.inference.evidence import InferenceEvidence, safe_evidence_fields
from agentic_harness.governance.guardrails import GuardrailIntervention

__all__ = [
    "GatewayInferenceError",
    "GuardrailIntervention",
    "LlmGuardrail",
    "InferenceEvidence",
    "converse_direct",
    "cache_usage_of",
    "cache_token_usage_of",
    "route_converse",
    "token_usage_of",
]


class GatewayInferenceError(RuntimeError):
    """A gateway inference call failed (transport, auth, or provider error).

    The engine treats this as the signal to fall back to a direct Bedrock call
    (subject to ``allow_direct_fallback``). The concrete gateway transport raises
    this — or a subclass — from the injected ``gateway_invoke`` seam.
    """


class LlmGuardrail(Protocol):
    """The guardrail binding the engine applies on the direct Bedrock path.

    Satisfied by an application adapter over ``agentic_harness.governance.guardrails.managed.converse`` (which
    reads the guardrail id/version from config and builds the block).
    """

    def config(self) -> dict | None:
        """Return the Converse ``guardrailConfig`` block, or ``None`` when off."""
        ...

    def intervened(self, result: dict) -> bool:
        """Return True when ``result`` shows a guardrail intervention."""
        ...

    def assessment_of(self, result: dict) -> Any:
        """Return the guardrail trace assessment from ``result`` (or None)."""
        ...


def token_usage_of(result: dict) -> tuple[int, int, int]:
    """Extract ``(input, output, total)`` token counts from a Converse result.

    Returns zeros for a missing/odd ``usage`` block; never raises.
    """
    usage = (result or {}).get("usage") or {}
    try:
        return (
            int(usage.get("inputTokens", 0) or 0),
            int(usage.get("outputTokens", 0) or 0),
            int(usage.get("totalTokens", 0) or 0),
        )
    except (TypeError, ValueError):
        return (0, 0, 0)


def cache_token_usage_of(result: dict) -> tuple[int, int]:
    """Extract ``(cache_read, cache_write)`` token counts from Converse usage.

    The gateway adapter maps provider-native names into Bedrock's
    ``cacheReadInputTokens``/``cacheWriteInputTokens`` fields before the result
    reaches this reusable engine. Missing or malformed fields safely become
    zeros.
    """
    usage = (result or {}).get("usage") or {}
    try:
        return (
            int(usage.get("cacheReadInputTokens", 0) or 0),
            int(usage.get("cacheWriteInputTokens", 0) or 0),
        )
    except (TypeError, ValueError):
        return (0, 0)


# Backward-compatible name retained for routing consumers introduced before the
# provider-normalized helper was named explicitly.
cache_usage_of = cache_token_usage_of


def converse_direct(bedrock_client: Any, **converse_kwargs) -> dict:
    """Invoke Bedrock ``converse`` directly and return the response dict.

    ``bedrock_client`` may be a zero-argument factory. This keeps gateway-first
    calls from constructing AWS clients or resolving credentials unless the
    direct route or fallback is actually used.
    """

    client = bedrock_client
    if not hasattr(client, "converse") and callable(client):
        client = client()
    return client.converse(**converse_kwargs)


def _strip_cache_points(value: Any) -> Any:
    if not isinstance(value, list):
        return value
    return [block for block in value if not (isinstance(block, dict) and "cachePoint" in block)]


def _prepare_model_payload(converse_kwargs: dict, model_id: str) -> tuple[dict, tuple[str, ...]]:
    """Remove request controls unsupported by the selected model.

    Model capability differences belong at the reusable invocation boundary so
    Gateway, direct Bedrock, retries, failover, evaluation, and application
    agents behave consistently. The caller's payload is never mutated.

    GPT-5.6 currently rejects ``temperature`` on the Bedrock/Mantle Responses
    path. Preserve it for every other model family and omit only that proven
    incompatible control.
    """

    normalized = model_id.lower()
    is_gpt_56 = "openai.gpt-5.6-" in normalized or normalized.startswith("gpt-5.6-")
    inference_config = converse_kwargs.get("inferenceConfig")
    if not is_gpt_56 or not isinstance(inference_config, dict):
        return converse_kwargs, ()
    if "temperature" not in inference_config:
        return converse_kwargs, ()

    prepared = dict(converse_kwargs)
    prepared_config = dict(inference_config)
    prepared_config.pop("temperature", None)
    prepared["inferenceConfig"] = prepared_config
    return prepared, ("temperature",)


def _prepare_direct_payload(converse_kwargs: dict, model_id: str) -> tuple[dict, bool]:
    """Remove controls unsupported by direct Converse for GPT-5.6.

    GPT-5.6 prompt caching is available through Responses, not Converse. The
    Gateway adapter maps markers to Responses breakpoints; a direct fallback
    must remove them instead of forwarding an invalid payload.
    """

    normalized = model_id.lower()
    if "openai.gpt-5.6-" not in normalized and not normalized.startswith("gpt-5.6-"):
        return converse_kwargs, False
    prepared = dict(converse_kwargs)
    if "system" in prepared:
        system = _strip_cache_points(prepared["system"])
        if system:
            prepared["system"] = system
        else:
            prepared.pop("system")
    prepared["messages"] = [
        {**message, "content": _strip_cache_points(message.get("content"))}
        for message in prepared.get("messages", []) or []
    ]
    return prepared, prepared != converse_kwargs


def route_converse(
    converse_kwargs: dict,
    *,
    bedrock_client: Any,
    model_id: str,
    gateway_invoke: Callable[[dict], dict] | None = None,
    allow_direct_fallback: bool = True,
    guardrail: LlmGuardrail | None = None,
    on_token_metric: Callable[..., None] | None = None,
    on_event: Callable[..., None] | None = None,
    span: Callable[..., Any] | None = None,
    evidence: InferenceEvidence | Any | None = None,
) -> dict:
    """Route a Converse call through the gateway (if any) or directly to Bedrock.

    Control flow:

    1. If ``gateway_invoke`` is provided, attempt it. On success, meter tokens and
       return. On :class:`GatewayInferenceError`, fall back to direct only when
       ``allow_direct_fallback`` is True (otherwise re-raise).
    2. Direct path: apply the guardrail block (if any and not already set), call
       Bedrock, meter tokens, and if the guardrail intervened raise
       :class:`GuardrailIntervention` rather than passing masked/blocked text on.

    ``converse_kwargs`` is the Bedrock Converse payload (``messages``, ``system``,
    ``inferenceConfig``, ``modelId``, ...); the engine does not mutate the
    caller's dict beyond adding ``guardrailConfig`` on the direct path.

    Observability seams (``span`` / ``on_event`` / ``on_token_metric``) are
    optional: when omitted, they default to ``agentic_harness.shared.observability``-backed
    implementations so a caller gets spans, events, and token metrics out of the
    box. An injected seam always wins over the default; pass ``lambda *a, **k:
    None`` (or a ``nullcontext`` factory for ``span``) to explicitly disable one.
    """
    from agentic_harness.execution.inference.observability import (
        default_on_event,
        default_on_token_metric,
        default_span,
    )

    if span is None:
        span = default_span
    if on_event is None:
        on_event = default_on_event
    if on_token_metric is None:
        on_token_metric = default_on_token_metric

    evidence_fields = safe_evidence_fields(evidence)
    span_cm = (
        span("llm.converse", route="auto", model=model_id, **evidence_fields)
        if span
        else nullcontext()
    )
    with span_cm:
        _event(
            on_event,
            "inference.request",
            route="auto",
            model=model_id,
            **evidence_fields,
        )
        prepared_kwargs, omitted_parameters = _prepare_model_payload(converse_kwargs, model_id)
        for parameter in omitted_parameters:
            _event(
                on_event,
                "llm_parameter_omitted",
                model=model_id,
                parameter=parameter,
                reason="unsupported_by_model",
                **evidence_fields,
            )

        if gateway_invoke is not None:
            try:
                result = gateway_invoke(prepared_kwargs)
                _event(
                    on_event,
                    "llm_converse",
                    route="gateway",
                    model=model_id,
                    **evidence_fields,
                )
                _event(
                    on_event,
                    "inference.outcome",
                    route="gateway",
                    model=model_id,
                    status="success",
                    **evidence_fields,
                )
                _meter(on_token_metric, result, model=model_id, route="gateway")
                return result
            except GatewayInferenceError as error:
                if not allow_direct_fallback:
                    _event(
                        on_event,
                        "inference.outcome",
                        route="gateway",
                        model=model_id,
                        status="failure",
                        error_type=type(error).__name__,
                        **evidence_fields,
                    )
                    raise
                _event(
                    on_event,
                    "inference.failover",
                    from_route="gateway",
                    to_route="direct",
                    model=model_id,
                    error_type=type(error).__name__,
                    **evidence_fields,
                )
        else:
            _event(
                on_event,
                "llm_converse",
                route="direct",
                model=model_id,
                **evidence_fields,
            )

        # Direct Bedrock path. The native guardrail is applied here only — a
        # gateway route that translates to another API cannot carry a Converse
        # guardrailConfig, so its guardrail is server-side there.
        direct_kwargs, cache_bypassed = _prepare_direct_payload(prepared_kwargs, model_id)
        if cache_bypassed:
            _event(
                on_event,
                "llm_prompt_cache_bypassed",
                route="direct",
                model=model_id,
                reason="responses_api_required",
                **evidence_fields,
            )
        guardrail_block = guardrail.config() if guardrail is not None else None
        if guardrail_block is not None and "guardrailConfig" not in direct_kwargs:
            direct_kwargs["guardrailConfig"] = guardrail_block

        try:
            result = converse_direct(bedrock_client, **direct_kwargs)
        except Exception as error:
            _event(
                on_event,
                "inference.outcome",
                route="direct",
                model=model_id,
                status="failure",
                error_type=type(error).__name__,
                **evidence_fields,
            )
            raise
        _meter(on_token_metric, result, model=model_id, route="direct")

        if guardrail is not None and guardrail_block is not None and guardrail.intervened(result):
            _event(
                on_event,
                "inference.outcome",
                route="direct",
                model=model_id,
                status="blocked",
                **evidence_fields,
            )
            raise GuardrailIntervention(
                result.get("stopReason", "guardrail_intervened"),
                guardrail.assessment_of(result),
            )
        _event(
            on_event,
            "inference.outcome",
            route="direct",
            model=model_id,
            status="success",
            **evidence_fields,
        )
        return result


def _event(on_event: Callable[..., None] | None, name: str, **fields: Any) -> None:
    if on_event is not None:
        on_event(name, **fields)


def _meter(on_token_metric: Callable[..., None] | None, result: dict, **kw: Any) -> None:
    if on_token_metric is not None:
        on_token_metric(result, **kw)
