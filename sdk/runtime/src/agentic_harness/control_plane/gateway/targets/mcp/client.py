"""Contract-backed MCP list/call transport for AgentCore Gateway."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Collection
from typing import Any

from agentic_harness.control_plane.gateway.errors import (
    GatewayError,
    GatewayProtocolError,
    GatewayTargetError,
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
    gateway_operation,
    journey_for,
)
from agentic_harness.control_plane.gateway.targets.common import (
    InvocationPolicy,
    invocation_envelope,
)
from agentic_harness.control_plane.gateway.targets.mcp.definition import McpTargetDefinition
from agentic_harness.control_plane.gateway.targets.mcp.scoping import (
    ToolAuthorizationPredicate,
    ToolSelectionEvidenceHook,
    require_tool_authorizer,
    select_task_scoped_tools,
)
from agentic_harness.control_plane.gateway.transport.http import (
    HttpTransport,
    raise_for_gateway_status,
)
from agentic_harness.control_plane.gateway.transport.wire import (
    BAGGAGE_HEADER,
    DEFAULT_MCP_PROTOCOL_VERSION,
    SESSION_HEADER,
    correlation_headers,
    json_body,
    resolve_journey_id,
)
from agentic_harness.shared.identity import (
    TOOL_INVOKE_ACTION,
    TOOL_LIST_ACTION,
    IdentityContext,
    IdentityService,
)
from agentic_harness.shared.observability import Instrumentation

_SIGV4_SERVICE = "bedrock-agentcore"
_MCP_PROTOCOL_VERSION = DEFAULT_MCP_PROTOCOL_VERSION
_SESSION_HEADER = SESSION_HEADER
_BAGGAGE_HEADER = BAGGAGE_HEADER

MCP_PROTOCOL_VERSION = DEFAULT_MCP_PROTOCOL_VERSION
MCP_SESSION_HEADER = SESSION_HEADER
TRACE_BAGGAGE_HEADER = BAGGAGE_HEADER


def resolve_advertised_tool_name(
    requested_name: str,
    advertised_names: list[str] | tuple[str, ...],
) -> str:
    """Resolve a logical MCP tool name to the exact name advertised by Gateway.

    AgentCore Gateway can expose a target-qualified tool with the target prefix
    repeated (for example ``target___target___tool``) even when the consumer's
    stable logical name is ``target___tool``. Exact names always win. A
    repetition-compatible or unqualified suffix is accepted only when it
    resolves uniquely; missing or ambiguous matches fail closed.
    """

    requested = requested_name.strip()
    if not requested:
        raise GatewayTargetError("requested gateway tool name must not be empty")

    names = tuple(dict.fromkeys(name.strip() for name in advertised_names if name.strip()))
    if requested in names:
        return requested

    requested_parts = requested.split("___")
    matches: list[str] = []
    if len(requested_parts) == 1:
        matches = [name for name in names if name.split("___")[-1] == requested]
    elif len(requested_parts) == 2:
        target, tool = requested_parts
        matches = [
            name
            for name in names
            if (parts := name.split("___"))
            and len(parts) >= 2
            and parts[-1] == tool
            and all(namespace == target for namespace in parts[:-1])
        ]
    else:
        matches = [name for name in names if name.endswith(f"___{requested}")]

    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise GatewayTargetError(f"gateway did not advertise requested tool {requested!r}")
    raise GatewayTargetError(f"gateway tool name {requested!r} resolved ambiguously")


def mcp_endpoint_url(gateway_url: str) -> str:
    """Normalize a Gateway base URL to its MCP protocol route."""

    HttpTransport.require_https(gateway_url)
    base = gateway_url.rstrip("/")
    return base if base.endswith("/mcp") else f"{base}/mcp"


def _default_definition(
    name: str,
    *,
    action: str,
    timeout: float,
    side_effecting: bool = False,
    authorization_mode: TargetAuthorizationMode = (
        TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
    ),
) -> McpTargetDefinition:
    return McpTargetDefinition(
        name=name,
        tool_names=(name,) if name != "gateway-tools" else (),
        identity=TargetIdentityPolicy(
            authorization_mode=authorization_mode,
            action=action,
            resource_type="Tool" if name != "gateway-tools" else "Gateway",
        ),
        invocation=InvocationPolicy(
            timeout_seconds=timeout,
            side_effecting=side_effecting,
            idempotent=not side_effecting,
        ),
    )


def _headers(
    *,
    url: str,
    body: bytes,
    region: str,
    definition: McpTargetDefinition,
    identity: IdentityContext | None,
    protocol_version: str,
    journey_id: str | None,
    application_job_id: str | None,
    signer: RequestSigner | None,
) -> dict[str, str]:
    base = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": protocol_version,
        **propagation_headers(definition, identity),
    }
    correlated = correlation_headers(
        base_headers=base,
        journey_id=journey_id,
        application_job_id=application_job_id,
    )
    return sign_gateway_request(
        signer=signer,
        method="POST",
        url=url,
        body=body,
        region=region,
        headers=correlated,
    )


def _unique_mcp_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON member")
        value[key] = item
    return value


def _invalid_mcp_constant(value: str) -> None:
    raise ValueError("non-finite JSON number")


def _mcp_json(text: str) -> Any:
    try:
        return json.loads(
            text, object_pairs_hook=_unique_mcp_object, parse_constant=_invalid_mcp_constant
        )
    except (ValueError, TypeError) as exc:
        raise GatewayProtocolError("gateway returned malformed MCP JSON") from exc


def _parse_mcp_response(
    content_type: str, text: str, *, expected_request_id: str | int | float | None = None
) -> dict[str, Any]:
    if "text/event-stream" in (content_type or "").lower():
        # SSE data lines form one JSON message per blank-line-delimited event.
        # Progress notifications are not responses and cannot satisfy a call.
        events: list[str] = []
        data: list[str] = []
        for line in [*text.splitlines(), ""]:
            if not line:
                if data:
                    events.append("\n".join(data))
                    data = []
            elif line.startswith("data:"):
                fragment = line[5:]
                data.append(fragment[1:] if fragment.startswith(" ") else fragment)
        responses: list[Any] = []
        for event in events:
            message = _mcp_json(event)
            if (
                isinstance(message, dict)
                and message.get("jsonrpc") == "2.0"
                and isinstance(message.get("method"), str)
                and "id" not in message
                and "result" not in message
                and "error" not in message
                and ("params" not in message or isinstance(message["params"], dict))
            ):
                continue
            responses.append(message)
        if len(responses) != 1:
            raise GatewayProtocolError("MCP SSE response requires exactly one response envelope")
        value = responses[0]
    else:
        value = _mcp_json(text)
    if not isinstance(value, dict):
        raise GatewayProtocolError("MCP response must be a JSON object")
    if value.get("jsonrpc") != "2.0":
        raise GatewayProtocolError("MCP response requires JSON-RPC version 2.0")
    response_id = value.get("id")
    if type(response_id) not in (str, int, float) or (
        type(response_id) is float and not math.isfinite(response_id)
    ):
        raise GatewayProtocolError("MCP response requires a non-null string or numeric request ID")
    if expected_request_id is not None and (
        type(response_id) is not type(expected_request_id) or response_id != expected_request_id
    ):
        raise GatewayProtocolError("MCP response does not match the outbound request ID")
    if ("result" in value) == ("error" in value):
        raise GatewayProtocolError("MCP response requires exactly one result or error")
    if "result" in value and not isinstance(value["result"], dict):
        raise GatewayProtocolError("MCP response result must be a JSON object")
    if "error" in value:
        error = value["error"]
        if (
            not isinstance(error, dict)
            or type(error.get("code")) is not int
            or not isinstance(error.get("message"), str)
        ):
            raise GatewayProtocolError("MCP response error requires an integer code and message")
    return value


def _unwrap_result(rpc: dict[str, Any], tool_name: str) -> dict[str, Any]:
    if "error" in rpc:
        raise GatewayTargetError(f"gateway tool {tool_name!r} reported an error")
    result = rpc.get("result", {})
    if isinstance(result, dict):
        if result.get("ok") is False:
            raise GatewayTargetError(f"gateway tool {tool_name!r} returned a typed error")
        if result.get("isError") is True:
            raise GatewayTargetError(f"gateway tool {tool_name!r} reported an execution error")
        if isinstance(result.get("structuredContent"), dict):
            structured = result["structuredContent"]
            if structured.get("ok") is False:
                raise GatewayTargetError(f"gateway tool {tool_name!r} returned a typed error")
            return structured
        content = result.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text" and "text" in part:
                    try:
                        parsed = json.loads(part["text"])
                    except (TypeError, json.JSONDecodeError):
                        return {"text": str(part["text"])}
                    if isinstance(parsed, dict) and parsed.get("ok") is False:
                        raise GatewayTargetError(
                            f"gateway tool {tool_name!r} returned a typed error"
                        )
                    return parsed if isinstance(parsed, dict) else {"result": parsed}
        return result
    return {"result": result}


parse_mcp_response = _parse_mcp_response
unwrap_mcp_result = _unwrap_result


def _rpc(
    *,
    gateway_url: str,
    request: dict[str, Any],
    region: str,
    definition: McpTargetDefinition,
    identity_service: IdentityService | None,
    identity: IdentityContext | None,
    identity_provider: IdentityProvider | None,
    journey_id: str | None,
    application_job_id: str | None,
    protocol_version: str,
    signer: RequestSigner | None,
    transport: HttpTransport | None,
    instrumentation: Instrumentation | None,
    evidence_sink: GatewayEvidenceSink | None,
    operation: str,
    resource_id: str,
    telemetry_attributes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    endpoint = mcp_endpoint_url(gateway_url)
    resolved_identity = resolve_identity(identity, identity_provider)
    resolved_journey_id = resolve_journey_id(journey_id, application_job_id)
    with journey_for(resolved_journey_id) as journey:
        emit_gateway_evidence(
            evidence_sink,
            "gateway.target.selected",
            definition=definition,
            identity=resolved_identity,
            journey=journey,
            attributes={"gateway.operation": operation},
        )
        try:
            decision = authorize_target(
                definition,
                identity_service=identity_service,
                identity=resolved_identity,
                resource_id=resource_id,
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
            request,
            correlation_id=resolved_journey_id,
        )
        body = json_body(envelope.payload)
        policy = definition.invocation
        http = transport or HttpTransport()
        with correlation_for(resolved_journey_id):
            return _execute_rpc(
                endpoint=endpoint,
                body=body,
                expected_request_id=envelope.payload["id"],
                region=region,
                definition=definition,
                resolved_identity=resolved_identity,
                protocol_version=protocol_version,
                journey_id=journey_id,
                application_job_id=application_job_id,
                signer=signer,
                http=http,
                instrumentation=instrumentation,
                operation=operation,
                telemetry_attributes=telemetry_attributes,
                policy=policy,
            )


def _execute_rpc(
    *,
    endpoint: str,
    body: bytes,
    expected_request_id: str | int,
    region: str,
    definition: McpTargetDefinition,
    resolved_identity: IdentityContext | None,
    protocol_version: str,
    journey_id: str | None,
    application_job_id: str | None,
    signer: RequestSigner | None,
    http: HttpTransport,
    instrumentation: Instrumentation | None,
    operation: str,
    telemetry_attributes: dict[str, Any] | None,
    policy: InvocationPolicy,
) -> dict[str, Any]:
    """Execute the already-authorized MCP request."""

    with gateway_operation(
        instrumentation_instance=instrumentation,
        operation=operation,
        definition=definition,
        endpoint=endpoint,
        identity=resolved_identity,
        attributes={
            "mcp.protocol.version": protocol_version,
            **dict(telemetry_attributes or {}),
        },
    ):
        headers = _headers(
            url=endpoint,
            body=body,
            region=region,
            definition=definition,
            identity=resolved_identity,
            protocol_version=protocol_version,
            journey_id=journey_id,
            application_job_id=application_job_id,
            signer=signer,
        )
        response = http.post(
            url=endpoint,
            body=body,
            headers=headers,
            timeout=policy.timeout_seconds,
            max_request_bytes=policy.max_request_bytes,
            max_response_bytes=policy.max_response_bytes,
        )
        raise_for_gateway_status(
            response,
            "gateway MCP request failed",
            policy_session_id=(
                resolved_identity.job.policy_session_id
                if resolved_identity is not None and resolved_identity.job is not None
                else None
            ),
        )
        rpc = _parse_mcp_response(
            response.headers.get("content-type", ""),
            response.text,
            expected_request_id=expected_request_id,
        )
        if "error" in rpc:
            raise GatewayTargetError("gateway MCP operation reported an error")
        if operation == "mcp.list":
            tools = rpc["result"].get("tools")
            if not isinstance(tools, list) or any(
                not isinstance(tool, dict)
                or not isinstance(tool.get("name"), str)
                or not tool["name"]
                for tool in tools
            ):
                raise GatewayProtocolError("MCP discovery requires tools with nonempty names")
        if operation == "mcp.call" and (
            "isError" in rpc["result"] and type(rpc["result"]["isError"]) is not bool
        ):
            raise GatewayProtocolError("MCP tool isError must be a boolean")
        if operation == "mcp.call" and (
            (
                "structuredContent" in rpc["result"]
                and not isinstance(rpc["result"]["structuredContent"], dict)
            )
            or ("content" in rpc["result"] and not isinstance(rpc["result"]["content"], list))
        ):
            raise GatewayProtocolError("MCP tool content requires its native object or array shape")
        # Classify target failures before the operation span can report success.
        if operation == "mcp.call":
            _unwrap_result(rpc, definition.name)
        return rpc


def list_tools_sigv4(
    gateway_url: str,
    region: str,
    timeout: float = 30.0,
    *,
    target_definition: McpTargetDefinition | None = None,
    identity_service: IdentityService | None = None,
    identity: IdentityContext | None = None,
    identity_provider: IdentityProvider | None = None,
    journey_id: str | None = None,
    application_job_id: str | None = None,
    protocol_version: str = DEFAULT_MCP_PROTOCOL_VERSION,
    signer: RequestSigner | None = None,
    transport: HttpTransport | None = None,
    instrumentation: Instrumentation | None = None,
    evidence_sink: GatewayEvidenceSink | None = None,
    task_tags: Collection[str] = (),
    capability_tags: Collection[str] = (),
    tool_authorizer: ToolAuthorizationPredicate | None = None,
    tool_selection_evidence_hook: ToolSelectionEvidenceHook | None = None,
) -> list[str]:
    """List MCP tools with optional task-scoped, authorization-aware narrowing."""

    definition = target_definition or _default_definition(
        "gateway-tools",
        action=TOOL_LIST_ACTION,
        timeout=timeout,
        authorization_mode=(
            TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
            if identity_service is not None
            else TargetAuthorizationMode.AGENTCORE_NATIVE
        ),
    )
    scope_requested = (
        definition.tool_scope is not None
        or bool(task_tags)
        or bool(capability_tags)
        or tool_authorizer is not None
    )
    resolved_tool_authorizer = require_tool_authorizer(tool_authorizer) if scope_requested else None
    rpc = _rpc(
        gateway_url=gateway_url,
        request={
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex,
            "method": "tools/list",
            "params": {},
        },
        region=region,
        definition=definition,
        identity_service=identity_service,
        identity=identity,
        identity_provider=identity_provider,
        journey_id=journey_id,
        application_job_id=application_job_id,
        protocol_version=protocol_version,
        signer=signer,
        transport=transport,
        instrumentation=instrumentation,
        evidence_sink=evidence_sink,
        operation="mcp.list",
        resource_id=definition.name,
    )
    if "error" in rpc:
        raise GatewayTargetError("gateway tools/list reported an error")
    tools = (rpc.get("result") or {}).get("tools") or []
    advertised = [
        str(tool["name"])
        for tool in tools
        if isinstance(tool, dict) and isinstance(tool.get("name"), str)
    ]
    if not scope_requested:
        return advertised
    return list(
        select_task_scoped_tools(
            definition,
            advertised,
            task_tags=task_tags,
            capability_tags=capability_tags,
            authorize=resolved_tool_authorizer,
            evidence_hook=tool_selection_evidence_hook,
        )
    )


def call_tool_sigv4(
    gateway_url: str,
    tool_name: str,
    arguments: dict[str, Any],
    region: str,
    timeout: float = 60.0,
    *,
    journey_id: str | None = None,
    application_job_id: str | None = None,
    application_id: str | None = None,
    interface: str | None = None,
    target_definition: McpTargetDefinition | None = None,
    identity_service: IdentityService | None = None,
    identity: IdentityContext | None = None,
    identity_provider: IdentityProvider | None = None,
    protocol_version: str = DEFAULT_MCP_PROTOCOL_VERSION,
    signer: RequestSigner | None = None,
    transport: HttpTransport | None = None,
    instrumentation: Instrumentation | None = None,
    evidence_sink: GatewayEvidenceSink | None = None,
) -> dict[str, Any]:
    """Invoke one MCP tool; side-effecting calls are never automatically replayed."""

    del application_id  # Correlation belongs in bounded OTel context, not metrics.
    definition = target_definition or _default_definition(
        tool_name,
        action=TOOL_INVOKE_ACTION,
        timeout=timeout,
        side_effecting=True,
        authorization_mode=(
            TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
            if identity_service is not None
            else TargetAuthorizationMode.AGENTCORE_NATIVE
        ),
    )
    rpc = _rpc(
        gateway_url=gateway_url,
        request={
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": dict(arguments or {})},
        },
        region=region,
        definition=definition,
        identity_service=identity_service,
        identity=identity,
        identity_provider=identity_provider,
        journey_id=journey_id,
        application_job_id=application_job_id,
        protocol_version=protocol_version,
        signer=signer,
        transport=transport,
        instrumentation=instrumentation,
        evidence_sink=evidence_sink,
        operation="mcp.call",
        resource_id=tool_name,
        telemetry_attributes={"gateway.interface": interface or "internal"},
    )
    return _unwrap_result(rpc, tool_name)


def mcp_correlation_headers(
    session_id: str | None,
    application_job_id: str | None,
    journey_id: str | None = None,
) -> dict[str, str]:
    """Build the stable MCP session and trace-correlation headers."""

    return correlation_headers(
        session_id=session_id,
        journey_id=journey_id,
        application_job_id=application_job_id,
    )


_correlation_headers = mcp_correlation_headers


__all__ = [
    "GatewayError",
    "call_tool_sigv4",
    "list_tools_sigv4",
    "MCP_PROTOCOL_VERSION",
    "MCP_SESSION_HEADER",
    "mcp_correlation_headers",
    "parse_mcp_response",
    "resolve_advertised_tool_name",
    "TRACE_BAGGAGE_HEADER",
    "unwrap_mcp_result",
    "_parse_mcp_response",
    "_unwrap_result",
    "_correlation_headers",
    "_MCP_PROTOCOL_VERSION",
    "_SESSION_HEADER",
    "_BAGGAGE_HEADER",
]
