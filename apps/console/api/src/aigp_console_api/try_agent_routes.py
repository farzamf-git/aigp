"""Try the agent (plan WP BLD-3): the Builder's first governed call from the Console.

The Console calls the use case's Runtime target on the AIGP demo Gateway, so the call passes the
same authorizer, interceptors, policies and budgets as live traffic. It forwards the signed-in
Builder's own access token (owner decision 2026-11-05): no machine token, no new app client. The
Gateway URL (``AIGP_TRY_AGENT_GATEWAY_URL``) comes from deployment configuration and the target per
use case from its registry record (T8.5b), never from the browser. With no configuration the route answers 503; an
unknown use case answers 404. Gateway error responses pass through unchanged.

``fault: "primary_server_error"`` asks the agent to request the hub's fallback drill alias: the Gateway sends it to
the primary target pinned to a model that target cannot serve, and its native fallback chain answers from the
secondary (acceptance E5, rule R4). Only a hardening profile with ``model_fault_injection = "on"`` (demo, np) forwards
it, with one audit log line; production refuses it with 403 ``FAULT_INJECTION_REFUSED``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field

from agentic_harness.control_plane.gateway.errors import GatewayError
from agentic_harness.control_plane.gateway.targets.runtime.client import a2a_invocation_url
from agentic_harness.control_plane.gateway.transport.http import HttpTransport
from agentic_harness.control_plane.gateway.transport.wire import SESSION_HEADER
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.propagation import (
    POLICY_SESSION_HEADER,
    RUNTIME_POLICY_SESSION_HEADER,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.demo_mode import hardening_profile

LOGGER = logging.getLogger(__name__)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
_REF = Field(min_length=1, max_length=512)
_TARGET_NAME = re.compile(r"^([0-9a-zA-Z][-]?){1,100}$")
_BEARER = re.compile(r"^Bearer [A-Za-z0-9._~+/=-]+$")
MAX_ANSWER_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 16 * 1024
TIMEOUT_SECONDS = 60.0


class TryAgentRequest(ImmutableSchema):
    application_ref: str = _REF
    use_case_ref: str = _REF
    prompt: str = Field(min_length=1, max_length=4096)
    fault: Literal["primary_server_error"] | None = None


class FaultInjectionRefused(HTTPException):
    """A forced primary failure under a hardening profile that does not allow it (production)."""

    def __init__(self) -> None:
        super().__init__(403, {"code": "FAULT_INJECTION_REFUSED",
                               "message": "This hardening profile does not allow a forced model failure."})


class TryAgentView(ImmutableSchema):
    use_case_ref: str
    status_code: int
    answer: str
    request_id: str | None = None
    session_id: str | None = None


def gateway_from_environment(environ=None, targets=None) -> tuple[str, object] | None:
    """The deployment-owned Gateway URL, with the target map (the registry's records, T8.5b); a malformed URL fails
    closed at start-up."""
    env = os.environ if environ is None else environ
    url = env.get("AIGP_TRY_AGENT_GATEWAY_URL")
    if not url or targets is None:
        return None
    try:
        HttpTransport.require_https(url)
    except GatewayError as error:
        raise RuntimeError("AIGP_TRY_AGENT_GATEWAY_URL must be an HTTPS Gateway URL") from error
    return url, targets


def try_agent_router(authorize_scope, *, gateway: tuple[str, object] | None = None,
                     transport: HttpTransport | None = None, targets=None) -> APIRouter:
    router = APIRouter(tags=["Build"])
    if gateway is None and transport is None:
        gateway = gateway_from_environment(targets=targets)
    http = transport or HttpTransport()

    @router.post("/v1/build/try-agent", response_model=TryAgentView)
    def try_agent(request: TryAgentRequest, http_request: Request, principal: Principal):
        principal.require("build:test")
        authorize_scope(principal, "build:test", request.application_ref)
        if not gateway:
            raise HTTPException(503, "Try the agent is not configured in this environment.")
        url, targets = gateway
        target = targets.get(request.use_case_ref)
        if target is None:
            raise HTTPException(404, "This use case has no deployed runtime to try yet.")
        # The Builder's own verified access token; the Gateway's CUSTOM_JWT authorizer checks it again.
        authorization = http_request.headers.get("authorization", "")
        if not _BEARER.fullmatch(authorization):
            raise HTTPException(401, "An access token is required.")
        session_id, trace_id = str(uuid.uuid4()), secrets.token_hex(16)
        payload = {"prompt": request.prompt}
        if request.fault is not None:
            if hardening_profile()[1].get("model_fault_injection") != "on":
                raise FaultInjectionRefused()
            LOGGER.warning("try-agent forced model failure", extra={
                "fault": request.fault, "use_case_ref": request.use_case_ref, "session_id": session_id,
                "subject_key": principal.identity.subject_key})
            payload["fault"] = request.fault
        try:
            # One attempt, bounded: a governed call is never retried behind the Builder's back.
            response = http.post(
                url=a2a_invocation_url(url, target),
                body=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                         "Authorization": authorization, POLICY_SESSION_HEADER: session_id,
                         # S in all three places; the user and client headers come from the Execution interceptor.
                         SESSION_HEADER: session_id, RUNTIME_POLICY_SESSION_HEADER: session_id,
                         "traceparent": f"00-{trace_id}-{secrets.token_hex(8)}-01"},
                timeout=TIMEOUT_SECONDS, max_request_bytes=MAX_REQUEST_BYTES, max_response_bytes=MAX_ANSWER_BYTES)
        except GatewayError as error:
            # The outcome is unknown; never report a synthetic answer.
            raise HTTPException(502, "The governed call did not complete; its outcome is unknown.") from error
        headers = {key.lower(): value for key, value in response.headers.items()}
        # The user-facing hop of the e2e observability mandate: the answer's keys, never its text.
        LOGGER.info("try-agent answer", extra={
            "event": "aigp.try_agent.response", "session.id": session_id, "trace_id": trace_id,
            "request_id": headers.get("x-amzn-requestid"), "status": response.status_code,
            "use_case_ref": request.use_case_ref})
        if response.is_error:
            # Owner rule: the Gateway's error codes pass through unchanged.
            return Response(content=response.text, status_code=response.status_code,
                            media_type=headers.get("content-type", "application/json"))
        return TryAgentView(use_case_ref=request.use_case_ref, status_code=response.status_code,
                            answer=response.text, request_id=headers.get("x-amzn-requestid"),
                            session_id=session_id)

    return router


__all__ = ["FaultInjectionRefused", "TryAgentRequest", "TryAgentView", "gateway_from_environment", "try_agent_router"]
