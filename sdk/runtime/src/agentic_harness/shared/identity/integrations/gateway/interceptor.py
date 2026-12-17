"""Optional fail-closed AgentCore Gateway Lambda interceptor extension."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Mapping

from agentic_harness.shared.gateway_interceptors import gateway_passthrough
from agentic_harness.shared.identity.authorization.models import AuthorizationRequest
from agentic_harness.shared.identity.authorization.service import IdentityService
from agentic_harness.shared.identity.context import IdentityContext, identity_scope
from agentic_harness.shared.identity.delegation.propagation import (
    identity_from_headers,
    identity_from_payload,
)
from agentic_harness.shared.identity.errors import AuthorizationDenied
from agentic_harness.shared.identity.integrations.gateway.actions import (
    gateway_target_context,
    http_authorization,
    mcp_authorization,
)


def _kind(event: Mapping) -> str:
    if "mcp" in event:
        return "mcp"
    if "http" in event:
        return "http"
    raise ValueError("unsupported AgentCore interceptor event")


def _request(event: Mapping) -> tuple[str, dict, dict[str, str]]:
    kind = _kind(event)
    request = event[kind].get("gatewayRequest") or {}
    headers = request.get("headers") or {}
    body = request.get("body") or {}
    if kind == "http" and isinstance(body, str):
        body = json.loads(base64.b64decode(body).decode("utf-8")) if body else {}
    return kind, body, headers


def _authorization(
    *,
    kind: str,
    gateway_request: Mapping,
    request_body: Mapping,
    identity: IdentityContext,
    leg: str,
    override_action: str | None = None,
) -> AuthorizationRequest:
    if kind == "mcp":
        params = request_body.get("params")
        action, resource_type, resource_id = mcp_authorization(
            str(request_body.get("method") or "unknown"),
            params if isinstance(params, Mapping) else {},
        )
    elif gateway_request:
        action, resource_type, resource_id = http_authorization(
            str(gateway_request.get("httpMethod") or "POST"),
            str(gateway_request.get("path") or "unknown"),
        )
    else:
        action = "gateway:response"
        resource_type = "Gateway"
        resource_id = (
            identity.workload.agentcore_workload_arn
            if identity.workload and identity.workload.agentcore_workload_arn
            else "unknown"
        )
    attributes = gateway_target_context(kind, gateway_request, request_body)
    attributes["interceptor_leg"] = leg
    if identity.workload and identity.workload.agentcore_workload_arn:
        attributes["gateway_arn"] = identity.workload.agentcore_workload_arn
    return AuthorizationRequest(
        context=identity,
        action=override_action or action,
        resource_type=resource_type,
        resource_id=resource_id,
        attributes=attributes,
    )


def _require_gateway_actor(identity: IdentityContext) -> None:
    """Reject interceptor execution without a deployment-established actor."""
    if identity.agent is None or identity.workload is None:
        raise ValueError("trusted Gateway agent/workload identity is required")


def passthrough(event: Mapping) -> dict:
    """Preserve the native request using its protocol's passthrough contract."""
    return gateway_passthrough(event)


def deny(event: Mapping, *, reason: str, status_code: int = 403) -> dict:
    kind = _kind(event)
    body = {"error": "access_denied", "reason": reason}
    if kind == "mcp":
        request_body = (event[kind].get("gatewayRequest") or {}).get("body") or {}
        response_body = {
            "jsonrpc": "2.0",
            "id": request_body.get("id"),
            "error": {"code": -32001, "message": "Access denied"},
        }
        transformed = {"statusCode": status_code, "body": response_body}
    else:
        transformed = {
            "statusCode": status_code,
            "contentType": "application/json",
            "body": base64.b64encode(json.dumps(body).encode("utf-8")).decode("ascii"),
        }
    return {
        "interceptorOutputVersion": "1.0",
        kind: {"transformedGatewayResponse": transformed},
    }


def _emit_interceptor_failure(service: IdentityService, leg: str) -> None:
    """Publish the InterceptorFailure signal via the service's metric sink.

    The bare ``except`` paths below fail closed to a deny transform; without a
    metric that fail-closed is silent. Emit ``InterceptorFailure`` (dimensioned by
    request/response ``leg``) so unexpected interceptor faults are observable and
    can be distinguished from ordinary authorization denials. Best-effort: a sink
    error must never turn a fail-closed deny into a raised exception.
    """
    sink = getattr(service, "_metric_sink", None)
    if sink is None:
        return
    try:
        sink.emit("InterceptorFailure", dimensions={"leg": leg})
    except Exception:  # pragma: no cover - metric emission is best-effort
        pass


def build_request_interceptor(
    service: IdentityService,
    *,
    base_identity: Callable[[Mapping], IdentityContext | None] | None = None,
):
    """Build an idempotent Lambda handler for MCP/HTTP request interception."""

    def handler(event: Mapping, lambda_context=None) -> dict:
        del lambda_context
        try:
            kind, body, headers = _request(event)
            base = base_identity(event) if base_identity else None
            identity = identity_from_headers(headers, base=base)
            if identity is None and isinstance(body, dict):
                identity = identity_from_payload(
                    body.get("_identity_context") or body.get("identity_context"),
                    base=base,
                )
            request_body = body if isinstance(body, dict) else {}
            identity = identity or IdentityContext()
            _require_gateway_actor(identity)
            gateway_request = event[kind].get("gatewayRequest") or {}
            with identity_scope(identity):
                service.authorize(
                    _authorization(
                        kind=kind,
                        gateway_request=gateway_request,
                        request_body=request_body,
                        identity=identity,
                        leg="request",
                    )
                )
            return passthrough(event)
        except AuthorizationDenied as exc:
            return deny(event, reason=exc.reason)
        except Exception:
            _emit_interceptor_failure(service, "request")
            return deny(event, reason="interceptor_validation_failed")

    return handler


def _response(event: Mapping) -> tuple[str, dict, dict[str, str]]:
    kind = _kind(event)
    response = event[kind].get("gatewayResponse") or {}
    headers = response.get("headers") or {}
    body = response.get("body") or {}
    if kind == "http" and isinstance(body, str):
        body = json.loads(base64.b64decode(body).decode("utf-8")) if body else {}
    return kind, body, headers


def response_passthrough(event: Mapping) -> dict:
    """Preserve the native response using its protocol's passthrough contract."""
    return gateway_passthrough(event, response=True)


def build_response_interceptor(
    service: IdentityService,
    *,
    base_identity: Callable[[Mapping], IdentityContext | None] | None = None,
    action: str = "gateway:response",
):
    """Build a fail-closed Lambda handler for MCP/HTTP RESPONSE interception.

    Symmetric to :func:`build_request_interceptor`: it restores the identity from
    the (request-echoed) headers/payload, authorizes the *outbound* response leg
    (so a response cannot leave for a caller no longer permitted — e.g. an
    authority revoked mid-call), and returns a protocol-preserving transform on
    allow. Any denial or error fails closed to the ``deny`` transform, so a
    response is never released when the check cannot be completed.
    """

    def handler(event: Mapping, lambda_context=None) -> dict:
        del lambda_context
        try:
            kind, body, headers = _response(event)
            base = base_identity(event) if base_identity else None
            identity = identity_from_headers(headers, base=base)
            if identity is None and isinstance(body, dict):
                identity = identity_from_payload(
                    body.get("_identity_context") or body.get("identity_context"),
                    base=base,
                )
            request = event[kind].get("gatewayRequest") or {}
            request_body = request.get("body") or {}
            if not isinstance(request_body, Mapping):
                request_body = {}
            identity = identity or IdentityContext()
            _require_gateway_actor(identity)
            with identity_scope(identity):
                service.authorize(
                    _authorization(
                        kind=kind,
                        gateway_request=request,
                        request_body=request_body,
                        identity=identity,
                        leg="response",
                        override_action=None if action == "gateway:response" else action,
                    )
                )
            return response_passthrough(event)
        except AuthorizationDenied as exc:
            return deny(event, reason=exc.reason)
        except Exception:
            _emit_interceptor_failure(service, "response")
            return deny(event, reason="interceptor_validation_failed")

    return handler
