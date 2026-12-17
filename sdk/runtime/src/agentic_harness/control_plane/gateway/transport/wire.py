"""Shared JSON/SSE and correlation helpers for Gateway target wire formats."""

from __future__ import annotations

import json
from typing import Any

from agentic_harness.control_plane.gateway.errors import GatewayProtocolError
from agentic_harness.shared.observability import inject_context_headers

SESSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
BAGGAGE_HEADER = "baggage"
# AgentCore Gateway currently advertises this version on its managed MCP
# endpoint. Standalone/local MCP servers negotiate their own supported version.
DEFAULT_MCP_PROTOCOL_VERSION = "2025-03-26"


def correlation_headers(
    *,
    base_headers: dict[str, str] | None = None,
    session_id: str | None = None,
    journey_id: str | None = None,
    application_job_id: str | None = None,
) -> dict[str, str]:
    """Inject trace context plus canonical and legacy journey correlation keys."""

    headers = inject_context_headers(base_headers)
    if session_id:
        headers[SESSION_HEADER] = session_id
    resolved_journey_id = resolve_journey_id(journey_id, application_job_id)
    if resolved_journey_id:
        baggage = headers.get(BAGGAGE_HEADER, "")
        members = [member.strip() for member in baggage.split(",") if member.strip()]
        member_keys = {member.partition("=")[0].strip() for member in members}
        if journey_id and "journey_id" not in member_keys:
            members.append(f"journey_id={resolved_journey_id}")
        if "application_job_id" not in member_keys:
            members.append(f"application_job_id={resolved_journey_id}")
        headers[BAGGAGE_HEADER] = ",".join(members)
    return headers


def resolve_journey_id(
    journey_id: str | None,
    application_job_id: str | None,
) -> str | None:
    """Resolve the canonical id while preserving the legacy argument."""

    if journey_id and application_job_id and journey_id != application_job_id:
        raise GatewayProtocolError(
            "journey_id and application_job_id must identify the same journey"
        )
    return journey_id or application_job_id


def parse_json_or_sse(content_type: str, text: str) -> Any:
    """Parse a JSON response or the final data event in a bounded SSE body."""

    payload = text
    if "text/event-stream" in (content_type or "").lower():
        data_events = [
            line[len("data:") :].strip()
            for line in text.splitlines()
            if line.strip().startswith("data:")
        ]
        if not data_events:
            raise GatewayProtocolError("SSE response contained no data event")
        payload = data_events[-1]
    try:
        return json.loads(payload)
    except (TypeError, json.JSONDecodeError) as exc:
        raise GatewayProtocolError("gateway returned malformed JSON") from exc


def json_body(value: Any) -> bytes:
    """Serialize a request deterministically for signing and transport."""

    try:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise GatewayProtocolError("gateway request was not JSON serializable") from exc
