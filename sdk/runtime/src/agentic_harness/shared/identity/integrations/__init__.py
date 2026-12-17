"""Lazy compatibility exports for optional framework/provider integrations."""

from typing import Any

__all__ = [
    "build_request_interceptor",
    "build_response_interceptor",
    "IdentityContextSourceAuthorizer",
    "IdentityContextScopeResolver",
    "identity_from_agentcore_context",
    "identity_from_temporal_payload",
    "outbound_agentcore_headers",
    "temporal_identity_payload",
]


def __getattr__(name: str) -> Any:
    """Load optional adapters only when their historical export is requested."""
    if name in {"identity_from_agentcore_context", "outbound_agentcore_headers"}:
        from agentic_harness.shared.identity.integrations import agentcore

        return getattr(agentcore, name)
    if name in {"build_request_interceptor", "build_response_interceptor"}:
        from agentic_harness.shared.identity.integrations.gateway import interceptor

        return getattr(interceptor, name)
    if name in {"identity_from_temporal_payload", "temporal_identity_payload"}:
        from agentic_harness.shared.identity.integrations import temporal

        return getattr(temporal, name)
    if name in {"IdentityContextSourceAuthorizer", "IdentityContextScopeResolver"}:
        from agentic_harness.shared.identity.integrations import context_sources

        return getattr(context_sources, name)
    raise AttributeError(name)
