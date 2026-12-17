"""Native AgentCore service integrations used by the Gateway data plane."""

from agentic_harness.control_plane.gateway.integrations.agentcore_identity import (
    IdentityProvider,
    authorize_target,
    propagation_headers,
    resolve_identity,
)
from agentic_harness.control_plane.gateway.integrations.agentcore_policy import (
    native_policy_references,
    uses_native_agentcore_policy,
)
from agentic_harness.control_plane.gateway.integrations.interceptors import (
    GatewayInterceptorHandler,
    compose_request_interceptors,
    compose_response_interceptors,
    is_passthrough_result,
)

__all__ = [
    "GatewayInterceptorHandler",
    "IdentityProvider",
    "authorize_target",
    "compose_request_interceptors",
    "compose_response_interceptors",
    "is_passthrough_result",
    "native_policy_references",
    "propagation_headers",
    "resolve_identity",
    "uses_native_agentcore_policy",
]
