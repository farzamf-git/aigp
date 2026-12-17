"""Wire serialization, SigV4 signing, and bounded HTTPS transport."""

from agentic_harness.control_plane.gateway.transport import http as _http
from agentic_harness.control_plane.gateway.transport.http import (
    GatewayHttpResponse,
    HttpTransport,
    _bounded_stream_post,
    raise_for_gateway_status,
    retry_after_seconds,
)
from agentic_harness.control_plane.gateway.transport.signing import (
    RequestSigner,
    sign_gateway_request,
)
from agentic_harness.control_plane.gateway.transport.wire import (
    BAGGAGE_HEADER,
    DEFAULT_MCP_PROTOCOL_VERSION,
    SESSION_HEADER,
    correlation_headers,
    json_body,
    parse_json_or_sse,
    resolve_journey_id,
)

# Compatibility for tests/callers that patch ``agentic_harness.control_plane.gateway.transport.time``.
time = _http.time

__all__ = [
    "BAGGAGE_HEADER",
    "DEFAULT_MCP_PROTOCOL_VERSION",
    "GatewayHttpResponse",
    "HttpTransport",
    "RequestSigner",
    "SESSION_HEADER",
    "_bounded_stream_post",
    "correlation_headers",
    "json_body",
    "parse_json_or_sse",
    "raise_for_gateway_status",
    "resolve_journey_id",
    "retry_after_seconds",
    "sign_gateway_request",
]
