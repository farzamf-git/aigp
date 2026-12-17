"""AgentCore Gateway MCP and inference-HTTP interceptor adapters.

The same deterministic/semantic routing that runs in-process (via
:class:`RoutingEngine`) can run **server-side** as an AgentCore Gateway REQUEST
interceptor: a Lambda the gateway invokes before the target, which returns a
``transformedGatewayRequest`` so *every* caller — including non-Python clients —
is routed consistently and the routing policy is centrally enforced.

This module adapts a :class:`Router` into that interceptor contract. It builds a
:class:`RouteRequest` from the interceptor event, asks the router for the target
chain, and rewrites the outbound gateway request to point at the chosen target
(the chain's first target; failover is a client-side concern the in-process
engine owns — an interceptor makes a single routing decision per call).

AgentCore uses two distinct payload contracts:

* MCP targets use ``mcp.gatewayRequest`` with a JSON body.
* Inference targets use ``http.gatewayRequest`` with a base64-encoded body.

The handler detects the contract from the event. Inference decisions are written
as target-qualified model IDs (``{targetName}/{modelId}``) so the selected
physical Gateway target—not merely the model—is authoritative.
"""

from __future__ import annotations

import base64
import json
from typing import Any

from agentic_harness.control_plane.routing.errors import NoRouteError, RoutePlanValidationError
from agentic_harness.control_plane.routing.plans.models import RouteRequest, RouteTarget
from agentic_harness.control_plane.routing.selection.routers import Router

_INTERCEPTOR_OUTPUT_VERSION = "1.0"


def _bounded_text(payload: dict[str, Any]) -> str | None:
    """Extract bounded routing text from OpenAI/Anthropic/MCP-shaped payloads."""

    parts: list[str] = []
    for key in ("prompt", "input", "text", "content"):
        value = payload.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
    for message in payload.get("messages") or ():
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(
                item["text"]
                for item in content
                if isinstance(item, dict) and isinstance(item.get("text"), str)
            )
    text = "\n".join(parts).strip()
    return text[:16_384] or None


def _decode_http_request(event: dict) -> tuple[dict, dict[str, Any]]:
    http = (event or {}).get("http") or {}
    gateway_request = http.get("gatewayRequest") or {}
    encoded = gateway_request.get("body")
    if not encoded:
        return gateway_request, {}
    if not isinstance(encoded, str):
        raise RoutePlanValidationError("Gateway inference interceptor body must be base64 text")
    try:
        decoded = base64.b64decode(encoded, validate=True)
        payload = json.loads(decoded)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RoutePlanValidationError(
            "Gateway inference interceptor body is not valid base64 JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise RoutePlanValidationError(
            "Gateway inference interceptor body must decode to an object"
        )
    return gateway_request, payload


def request_from_event(event: dict) -> RouteRequest:
    """Build a :class:`RouteRequest` from a gateway REQUEST-interceptor event.

    Reads the inbound gateway request payload; maps common fields (agent/task/
    tenant/tags) from the request context/arguments when present, and the prompt
    text (for semantic routing) from the request body. Missing fields default
    empty — the router simply has less to match on.
    """
    context = (event or {}).get("context") or {}
    if "http" in (event or {}):
        gateway_request, payload = _decode_http_request(event)
        transport = "http"
    else:
        mcp = (event or {}).get("mcp") or {}
        gateway_request = mcp.get("gatewayRequest") or {}
        body = gateway_request.get("body")
        args = gateway_request.get("arguments") or gateway_request.get("params") or body or {}
        payload = args if isinstance(args, dict) else {}
        transport = "mcp"
    text = _bounded_text(payload)

    return RouteRequest(
        agent=context.get("agent") or payload.get("agent"),
        task=context.get("task") or payload.get("task"),
        tenant=context.get("tenant"),
        tags=tuple(context.get("tags", []) or ()),
        prompt_chars=len(text) if text else 0,
        text=text,
        attributes={
            "gateway_transport": transport,
            "http_method": gateway_request.get("httpMethod") or gateway_request.get("method"),
            "path": gateway_request.get("path"),
            "requested_model_present": isinstance(payload.get("model"), str),
        },
    )


def apply_target(gateway_request: dict, target: RouteTarget) -> dict:
    """Rewrite a legacy MCP-shaped routing request.

    This compatibility helper remains for MCP interceptor consumers. Native
    inference interception uses :func:`apply_inference_target`.
    """
    out = dict(gateway_request)
    args = dict(out.get("arguments") or out.get("params") or {})
    args["model"] = target.model_id
    if "arguments" in out:
        out["arguments"] = args
    else:
        out["params"] = args
    out["x-agentic-route"] = {"target": target.name, "region": target.region}
    out["x-agentic-route"].update(
        {
            "targetRef": target.ref,
            "gatewayTargetRef": target.gateway_target_ref or "",
            "contractRef": target.contract_ref or "",
        }
    )
    return out


def apply_inference_target(gateway_request: dict, target: RouteTarget) -> dict:
    """Rewrite a base64 HTTP inference body to the selected physical target."""

    encoded = gateway_request.get("body")
    if not isinstance(encoded, str):
        raise RoutePlanValidationError("Gateway inference request has no encoded body")
    try:
        payload = json.loads(base64.b64decode(encoded, validate=True))
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise RoutePlanValidationError("Gateway inference request body is invalid") from exc
    if not isinstance(payload, dict):
        raise RoutePlanValidationError("Gateway inference request body must be an object")
    target_name = target.gateway_target_name
    if not target_name:
        raise RoutePlanValidationError(
            f"target {target.name!r} has no versioned physical Gateway target"
        )
    payload["model"] = f"{target_name}/{target.model_id}"
    transformed = dict(gateway_request)
    transformed["body"] = base64.b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    return transformed


def make_interceptor_handler(
    router: Router,
    *,
    fail_closed: bool = True,
    authorize_route_selection=None,
    validate_target=None,
):
    """Build a gateway REQUEST-interceptor ``handler(event, context)`` from a router.

    The returned handler routes the request and returns the
    ``transformedGatewayRequest`` envelope. Production defaults fail closed:
    no route, an empty chain, or a target-definition validation failure raises
    and therefore denies the interceptor invocation. When supplied,
    ``authorize_route_selection`` runs before the router can access embeddings
    or a vector store. ``fail_closed=False`` is a compatibility option for
    isolated tests only.
    """

    def handler(event: dict, _context: Any = None) -> dict:
        is_http = "http" in (event or {})
        envelope = (event or {}).get("http" if is_http else "mcp") or {}
        gateway_request = envelope.get("gatewayRequest") or {}
        request = request_from_event(event)
        if authorize_route_selection is not None:
            authorize_route_selection(request)
        chain = router.route(request)
        if not chain or not chain.targets:
            if fail_closed:
                raise NoRouteError("Gateway interceptor could not resolve a governed route")
            if is_http:
                return {
                    "interceptorOutputVersion": _INTERCEPTOR_OUTPUT_VERSION,
                    "http": {},
                }
            transformed = gateway_request
        else:
            target = chain.targets[0]
            if validate_target is not None:
                try:
                    validate_target(target)
                except Exception as exc:
                    raise RoutePlanValidationError(
                        f"Gateway interceptor rejected target {target.name!r}"
                    ) from exc
            transformed = (
                apply_inference_target(gateway_request, target)
                if is_http
                else apply_target(gateway_request, target)
            )
        return {
            "interceptorOutputVersion": _INTERCEPTOR_OUTPUT_VERSION,
            "http" if is_http else "mcp": {"transformedGatewayRequest": transformed},
        }

    return handler
