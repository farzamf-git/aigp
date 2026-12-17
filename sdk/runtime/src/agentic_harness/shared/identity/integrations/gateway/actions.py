"""Canonical authorization action/resource mapping for Gateway traffic."""

from __future__ import annotations

from collections.abc import Mapping

TOOL_INVOKE_ACTION = "tool:invoke"
TOOL_LIST_ACTION = "tool:list"
API_INVOKE_ACTION = "api:invoke"


def _target_name_from_tool(tool_name: str) -> str | None:
    target, separator, _tool = tool_name.partition("___")
    return target if separator and target else None


def _target_name_from_path(path: str) -> str | None:
    segments = [segment for segment in path.split("/") if segment]
    return segments[0] if segments else None


def mcp_authorization(method: str, params: Mapping | None = None) -> tuple[str, str, str]:
    """Map one MCP method to the exact identity action and resource."""

    params = params or {}
    if method == "tools/call":
        return TOOL_INVOKE_ACTION, "Tool", str(params.get("name") or "unknown")
    if method == "tools/list":
        return TOOL_LIST_ACTION, "Gateway", "gateway-tools"
    return f"mcp:{method}", "Gateway", method


def http_authorization(method: str, path: str) -> tuple[str, str, str]:
    """Map one HTTP Gateway route to the shared API invocation vocabulary."""

    return API_INVOKE_ACTION, "GatewayRoute", f"{method.upper()} {path}"


def gateway_target_context(
    kind: str,
    gateway_request: Mapping | None,
    request_body: Mapping | None,
) -> dict[str, str]:
    """Extract bounded target evidence when AgentCore exposes it."""
    request = gateway_request or {}
    body = request_body or {}
    attributes: dict[str, str] = {}
    for source_key, attribute_key in (
        ("targetId", "target_id"),
        ("targetName", "target_name"),
    ):
        value = request.get(source_key)
        if value:
            attributes[attribute_key] = str(value)
    if kind == "mcp":
        params = body.get("params")
        tool_name = str(params.get("name") or "") if isinstance(params, Mapping) else ""
        inferred = _target_name_from_tool(tool_name)
    else:
        inferred = _target_name_from_path(str(request.get("path") or ""))
    if inferred and "target_name" not in attributes:
        attributes["target_name"] = inferred
    return attributes


__all__ = [
    "API_INVOKE_ACTION",
    "TOOL_INVOKE_ACTION",
    "TOOL_LIST_ACTION",
    "gateway_target_context",
    "http_authorization",
    "mcp_authorization",
]
