"""Protocol-preserving AgentCore Gateway interceptor wire output."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any


def gateway_passthrough(
    event: Mapping[str, Any], *, response: bool = False
) -> dict[str, Any]:
    """Preserve MCP payloads explicitly; HTTP supports an empty transform.

    MCP's documented passthrough contract returns the parsed request body or
    response body/status, rather than HTTP's empty-envelope convention.
    Missing MCP input must never manufacture a successful empty JSON object.
    """
    protocols = [name for name in ("http", "mcp") if isinstance(event.get(name), Mapping)]
    if len(protocols) != 1:
        raise ValueError("unsupported AgentCore Gateway interceptor event")
    protocol = protocols[0]
    if protocol == "http":
        return {"interceptorOutputVersion": "1.0", "http": {}}
    key = "gatewayResponse" if response else "gatewayRequest"
    original = event["mcp"].get(key)
    if not isinstance(original, Mapping) or "body" not in original:
        raise ValueError(f"MCP {key}.body is required")
    body = original["body"]
    if not isinstance(body, Mapping) and not (response and body in (None, "")):
        raise ValueError(f"MCP {key}.body must be a parsed JSON object")
    transformed = {"body": deepcopy(body)}
    if response:
        status = original.get("statusCode", 200)
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise ValueError("MCP gatewayResponse.statusCode must be a valid HTTP status")
        transformed["statusCode"] = status
    output_key = "transformedGatewayResponse" if response else "transformedGatewayRequest"
    return {"interceptorOutputVersion": "1.0", "mcp": {output_key: transformed}}
