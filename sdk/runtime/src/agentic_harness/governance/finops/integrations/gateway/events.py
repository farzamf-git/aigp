"""AgentCore Gateway HTTP and MCP interceptor event adapters."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentic_harness.shared.gateway_interceptors import gateway_passthrough


class GatewayEventError(ValueError):
    """Raised when an interceptor event does not match the Gateway contract."""


def event_protocol(event: Mapping[str, Any]) -> str:
    """Return the protocol envelope even when its request body is malformed."""

    for name in ("http", "mcp"):
        if isinstance(event.get(name), Mapping):
            return name
    raise GatewayEventError("unsupported AgentCore Gateway interceptor event")


def _body(value: Any, *, encoded: bool) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if not isinstance(value, str):
        raise GatewayEventError("Gateway body must be an object or base64 text")
    try:
        raw = base64.b64decode(value).decode("utf-8") if encoded else value
        decoded = json.loads(raw)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GatewayEventError("Gateway body is not valid JSON") from exc
    if not isinstance(decoded, dict):
        raise GatewayEventError("Gateway body must decode to an object")
    return decoded


@dataclass(frozen=True, slots=True)
class GatewayRequest:
    """Normalized request-side interceptor input."""

    protocol: str
    request_id: str
    body: dict[str, Any]
    headers: dict[str, str]
    path: str | None = None
    method: str | None = None
    target_id: str | None = None
    target_name: str | None = None

    @property
    def model(self) -> str | None:
        value = self.body.get("model") or self.body.get("modelId")
        return str(value) if value else None


@dataclass(frozen=True, slots=True)
class GatewayResponse:
    """Normalized response-side interceptor input."""

    protocol: str
    request_id: str
    body: Any
    headers: dict[str, str]
    status_code: int
    content_type: str


def request_id(event: Mapping[str, Any], lambda_context: Any = None) -> str:
    """Return Gateway's stable request/response correlation identifier."""

    custom = getattr(getattr(lambda_context, "client_context", None), "custom", None) or {}
    # Never the Lambda's own aws_request_id: it differs per invocation, so request and response would not join.
    value = custom.get("REQUEST_ID") or event.get("requestId") or event.get("request_id")
    if not value:
        raise GatewayEventError("Gateway REQUEST_ID is required")
    return str(value)


def parse_request(event: Mapping[str, Any], lambda_context: Any = None) -> GatewayRequest:
    protocol = event_protocol(event)
    wrapper = event[protocol]
    request = wrapper.get("gatewayRequest")
    if not isinstance(request, Mapping):
        raise GatewayEventError("gatewayRequest is required")
    if protocol == "mcp":
        gateway_passthrough(event)
    headers = {str(key).lower(): str(value) for key, value in (request.get("headers") or {}).items()}
    return GatewayRequest(
        protocol=protocol,
        request_id=request_id(event, lambda_context),
        body=_body(request.get("body"), encoded=protocol == "http"),
        headers=headers,
        path=str(request["path"]) if request.get("path") else None,
        method=str(request["httpMethod"]) if request.get("httpMethod") else None,
        target_id=str(request["targetId"]) if request.get("targetId") else None,
        target_name=str(request["targetName"]) if request.get("targetName") else None,
    )


def parse_response(event: Mapping[str, Any], lambda_context: Any = None) -> GatewayResponse:
    protocol = event_protocol(event)
    wrapper = event[protocol]
    response = wrapper.get("gatewayResponse")
    if not isinstance(response, Mapping):
        raise GatewayEventError("gatewayResponse is required")
    if protocol == "mcp":
        gateway_passthrough(event, response=True)
    headers = {
        str(key).lower(): str(value) for key, value in (response.get("headers") or {}).items()
    }
    content_type = str(response.get("contentType") or headers.get("content-type") or "")
    return GatewayResponse(
        protocol=protocol,
        request_id=request_id(event, lambda_context),
        body=response.get("body"),
        headers=headers,
        status_code=int(response.get("statusCode") or 200),
        content_type=content_type,
    )


def passthrough(
    protocol: str,
    *,
    event: Mapping[str, Any] | None = None,
    response: bool = False,
) -> dict[str, Any]:
    if protocol == "http":
        return {"interceptorOutputVersion": "1.0", "http": {}}
    if protocol != "mcp" or event is None or event_protocol(event) != protocol:
        raise GatewayEventError("MCP passthrough requires its original native event")
    return gateway_passthrough(event, response=response)


def deny(
    request: GatewayRequest,
    *,
    reason: str,
    status_code: int = 403,
    error_code: str = "BUDGET_EXCEEDED",
) -> dict[str, Any]:
    return deny_protocol(
        request.protocol,
        request_body=request.body,
        reason=reason,
        status_code=status_code,
        error_code=error_code,
    )


def deny_protocol(
    protocol: str,
    *,
    request_body: Mapping[str, Any] | None = None,
    reason: str,
    status_code: int = 403,
    error_code: str = "BUDGET_EXCEEDED",
) -> dict[str, Any]:
    """Build a denial without requiring a fully parseable request event."""

    if protocol not in {"http", "mcp"}:
        raise GatewayEventError(f"unsupported AgentCore Gateway protocol: {protocol}")
    if protocol == "mcp":
        transformed = {
            "statusCode": status_code,
            "body": {
                "jsonrpc": "2.0",
                "id": (request_body or {}).get("id"),
                "error": {"code": -32002, "message": error_code},
            },
        }
    else:
        body = base64.b64encode(
            json.dumps(
                {
                    "error": {
                        "type": "finops_denied",
                        "code": error_code,
                        "reason": reason,
                    }
                },
                separators=(",", ":"),
            ).encode("utf-8")
        ).decode("ascii")
        transformed = {
            "statusCode": status_code,
            "headers": {"content-type": "application/json"},
            "contentType": "application/json",
            "body": body,
        }
    return {
        "interceptorOutputVersion": "1.0",
        protocol: {"transformedGatewayResponse": transformed},
    }
