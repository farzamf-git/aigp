"""Composition helpers for AgentCore Gateway's single interceptor slot per leg."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from agentic_harness.shared.gateway_interceptors import gateway_passthrough

GatewayInterceptorHandler = Callable[[Mapping[str, Any], Any], Mapping[str, Any]]


def _protocol(event: Mapping[str, Any]) -> str:
    for name in ("http", "mcp"):
        if isinstance(event.get(name), Mapping):
            return name
    raise ValueError("unsupported AgentCore Gateway interceptor event")


def is_passthrough_result(
    result: Mapping[str, Any],
    *,
    protocol: str,
    event: Mapping[str, Any] | None = None,
    response: bool = False,
) -> bool:
    """Return whether a handler left the selected Gateway envelope unchanged."""

    if result.get("interceptorOutputVersion") != "1.0":
        raise ValueError("interceptor result has an unsupported output version")
    envelope = result.get(protocol)
    if not isinstance(envelope, Mapping):
        raise ValueError(f"interceptor result has no {protocol!r} envelope")
    if not envelope:
        return True
    # An explicit unchanged MCP body is wire passthrough, not a transform that
    # may suppress a later authorization denial or response filter.
    if event is None:
        return False
    try:
        expected = gateway_passthrough(event, response=response)
    except ValueError:
        return False
    # Python equality conflates JSON true and 1; a changed JSON-RPC identifier
    # must remain a transform, rather than being discarded as unchanged.
    return json.dumps(result, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False
    )


def compose_request_interceptors(
    *handlers: GatewayInterceptorHandler,
) -> GatewayInterceptorHandler:
    """Run request controls in order, carrying request rewrites forward.

    Put authorization and validation controls before controls that reserve
    capacity or money. A response transform (for example a denial) stops the
    chain. A request transform (for example governed routing) becomes the input
    to later controls, so admission prices the selected physical target.
    """

    if not handlers:
        raise ValueError("at least one request interceptor is required")

    def composed(event: Mapping[str, Any], context: Any = None) -> Mapping[str, Any]:
        protocol = _protocol(event)
        current_event: Mapping[str, Any] = event
        transformed_request: Mapping[str, Any] | None = None
        result: Mapping[str, Any] | None = None
        for handler in handlers:
            result = handler(current_event, context)
            if is_passthrough_result(result, protocol=protocol, event=current_event):
                continue
            envelope = result[protocol]
            if "transformedGatewayResponse" in envelope:
                return result
            request = envelope.get("transformedGatewayRequest")
            if not isinstance(request, Mapping):
                raise ValueError("request interceptor returned an unsupported transform")
            transformed_request = request
            current_wrapper = current_event[protocol]
            current_event = {
                **current_event,
                protocol: {
                    **current_wrapper,
                    "gatewayRequest": dict(request),
                },
            }
        if result is None:  # pragma: no cover - guarded when the chain is built.
            raise RuntimeError("request interceptor chain produced no result")
        if transformed_request is not None:
            return {
                "interceptorOutputVersion": "1.0",
                protocol: {"transformedGatewayRequest": dict(transformed_request)},
            }
        return gateway_passthrough(current_event)

    return composed


def compose_response_interceptors(
    *handlers: GatewayInterceptorHandler,
) -> GatewayInterceptorHandler:
    """Run every response control and return the first transformed result.

    Response handlers may own independent cleanup, settlement, or audit work.
    The chain therefore executes every handler even when an earlier handler
    denies or transforms the response. If a handler raises, later handlers still
    run before the first exception is re-raised.
    """

    if not handlers:
        raise ValueError("at least one response interceptor is required")

    def composed(event: Mapping[str, Any], context: Any = None) -> Mapping[str, Any]:
        protocol = _protocol(event)
        first_transform: Mapping[str, Any] | None = None
        first_passthrough: Mapping[str, Any] | None = None
        first_error: Exception | None = None
        for handler in handlers:
            try:
                result = handler(event, context)
                if is_passthrough_result(result, protocol=protocol, event=event, response=True):
                    first_passthrough = first_passthrough or result
                elif first_transform is None:
                    first_transform = result
            except Exception as exc:  # noqa: PERF203 - every cleanup handler must run.
                first_error = first_error or exc
        if first_error is not None:
            raise first_error
        if first_transform is not None:
            return first_transform
        if first_passthrough is None:  # pragma: no cover - handlers must return or raise.
            raise RuntimeError("response interceptor chain produced no result")
        return gateway_passthrough(event, response=True)

    return composed


__all__ = [
    "GatewayInterceptorHandler",
    "compose_request_interceptors",
    "compose_response_interceptors",
    "is_passthrough_result",
]
