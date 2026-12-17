"""Compatibility facade for the optional Gateway interceptor extension."""

from agentic_harness.shared.identity.integrations.gateway.interceptor import (
    build_request_interceptor,
    build_response_interceptor,
    deny,
    passthrough,
    response_passthrough,
)

__all__ = [
    "build_request_interceptor",
    "build_response_interceptor",
    "deny",
    "passthrough",
    "response_passthrough",
]
