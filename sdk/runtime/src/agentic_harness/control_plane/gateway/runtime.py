"""Compatibility imports for the AgentCore Runtime target module."""

from agentic_harness.control_plane.gateway.targets.runtime.client import (
    _a2a_invocation_url,
    _parse_agent_response,
    a2a_invocation_url,
    invoke_runtime_via_gateway,
    parse_runtime_response,
)

__all__ = [
    "a2a_invocation_url",
    "invoke_runtime_via_gateway",
    "parse_runtime_response",
    "_a2a_invocation_url",
    "_parse_agent_response",
]
