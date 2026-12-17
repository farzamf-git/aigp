"""Path-based AgentCore Runtime invocation through a no-protocol gateway."""

from __future__ import annotations

from typing import Any

from agentic_harness.control_plane.gateway.errors import (
    GatewayAuthorizationError,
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
from agentic_harness.control_plane.gateway.targets.runtime.definition import RuntimeTargetDefinition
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
from agentic_harness.shared.identity.context import current_identity
from agentic_harness.shared.identity.propagation import propagation_payload
from agentic_harness.shared.observability import Instrumentation


def a2a_invocation_url(gateway_url: str, target_name: str) -> str:
    """Compose ``/{target}/invocations`` from a bare or MCP-suffixed gateway URL."""

    HttpTransport.require_https(gateway_url)
    base = gateway_url.rstrip("/")
    if base.endswith("/mcp"):
        base = base[: -len("/mcp")].rstrip("/")
    return f"{base}/{target_name}/invocations"


_a2a_invocation_url = a2a_invocation_url


def _default_definition(
    target_name: str,
    timeout: float,
    authorization_mode: TargetAuthorizationMode,
) -> RuntimeTargetDefinition:
    return RuntimeTargetDefinition(
        name=target_name,
        identity=TargetIdentityPolicy(
            authorization_mode=authorization_mode,
            action="gateway:runtime/invoke",
            resource_type="AgentRuntime",
        ),
        invocation=InvocationPolicy(
            timeout_seconds=timeout,
            side_effecting=True,
            idempotent=False,
        ),
    )


def parse_runtime_response(content_type: str, text: str) -> dict[str, Any]:
    value = parse_json_or_sse(content_type, text)
    if not isinstance(value, dict):
        raise GatewayProtocolError("runtime target response must be a JSON object")
    return value


_parse_agent_response = parse_runtime_response


def invoke_runtime_via_gateway(
    gateway_url: str,
    target_name: str,
    payload: dict[str, Any],
    region: str,
    timeout: float = 120.0,
    *,
    session_id: str | None = None,
    journey_id: str | None = None,
    application_job_id: str | None = None,
    target_definition: RuntimeTargetDefinition | None = None,
    identity_service: IdentityService | None = None,
    identity: IdentityContext | None = None,
    identity_provider: IdentityProvider | None = None,
    signer: RequestSigner | None = None,
    transport: HttpTransport | None = None,
    instrumentation: Instrumentation | None = None,
    evidence_sink: GatewayEvidenceSink | None = None,
) -> dict[str, Any]:
    """Invoke a runtime target with contracts, identity, propagation, and tracing."""

    definition = target_definition or _default_definition(
        target_name,
        timeout,
        (
            TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE
            if identity_service is not None
            else TargetAuthorizationMode.AGENTCORE_NATIVE
        ),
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
            attributes={"gateway.operation": "runtime.invoke"},
        )
        try:
            decision = authorize_target(
                definition,
                identity_service=identity_service,
                identity=resolved_identity,
                resource_id=target_name,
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
        envelope = invocation_envelope(
            definition,
            payload,
            correlation_id=resolved_journey_id,
        )
        wire_payload = dict(envelope.payload)
        if definition.identity.propagate_job_identity:
            identity_payload = propagation_payload(resolved_identity or current_identity())
            if identity_payload:
                wire_payload["_identity_context"] = identity_payload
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

        body = json_body(wire_payload)
        url = a2a_invocation_url(gateway_url, target_name)
        policy = definition.invocation
        http = transport or HttpTransport()

        with correlation_for(resolved_journey_id):
            return _invoke_authorized_runtime(
                definition=definition,
                resolved_identity=resolved_identity,
                instrumentation=instrumentation,
                url=url,
                session_id=session_id,
                journey_id=journey_id,
                application_job_id=application_job_id,
                body=body,
                region=region,
                signer=signer,
                http=http,
                policy=policy,
                target_name=target_name,
            )


def _invoke_authorized_runtime(
    *,
    definition: RuntimeTargetDefinition,
    resolved_identity: IdentityContext | None,
    instrumentation: Instrumentation | None,
    url: str,
    session_id: str | None,
    journey_id: str | None,
    application_job_id: str | None,
    body: bytes,
    region: str,
    signer: RequestSigner | None,
    http: HttpTransport,
    policy: InvocationPolicy,
    target_name: str,
) -> dict[str, Any]:
    """Execute an authorized runtime delegation."""

    with gateway_operation(
        instrumentation_instance=instrumentation,
        operation="runtime.invoke",
        definition=definition,
        endpoint=url,
        identity=resolved_identity,
        attributes={
            "gateway.session.present": bool(session_id),
        },
    ):
        base_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **propagation_headers(definition, resolved_identity),
        }
        traced_headers = correlation_headers(
            base_headers=base_headers,
            session_id=session_id,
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
        data = parse_runtime_response(
            response.headers.get("content-type", ""),
            response.text,
        )
        if response.status_code in {401, 403}:
            raise_for_gateway_status(
                response,
                f"runtime target {target_name!r} authorization failed",
                error_type=GatewayAuthorizationError,
            )
        if response.status_code == 424 and "error" in data:
            raise GatewayTargetError(
                f"runtime target {target_name!r} reported an application error"
            )
        raise_for_gateway_status(response, f"runtime target {target_name!r} failed")
        if "error" in data:
            raise GatewayTargetError(
                f"runtime target {target_name!r} reported an application error"
            )
        return data


__all__ = [
    "a2a_invocation_url",
    "invoke_runtime_via_gateway",
    "parse_runtime_response",
    "_a2a_invocation_url",
    "_parse_agent_response",
]
