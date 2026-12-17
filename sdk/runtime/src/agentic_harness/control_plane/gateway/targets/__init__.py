"""Gateway target definitions grouped by target kind.

Exports are resolved lazily so importing a low-level definition does not load
every target adapter or create cross-target initialization cycles.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "ApiGatewayTargetDefinition": "agentic_harness.control_plane.gateway.targets.api.definition",
    "GatewayTargetDefinition": "agentic_harness.control_plane.gateway.targets.common",
    "InferenceTargetDefinition": "agentic_harness.control_plane.gateway.targets.inference.definition",
    "InvocationPolicy": "agentic_harness.control_plane.gateway.targets.common",
    "McpTargetDefinition": "agentic_harness.control_plane.gateway.targets.mcp.definition",
    "OAuthFlow": "agentic_harness.control_plane.gateway.targets.credentials",
    "RuntimeTargetDefinition": "agentic_harness.control_plane.gateway.targets.runtime.definition",
    "TargetAuthentication": "agentic_harness.control_plane.gateway.targets.credentials",
    "TargetAuthorizationMode": "agentic_harness.control_plane.gateway.integrations.agentcore_identity",
    "TargetCredentialPolicy": "agentic_harness.control_plane.gateway.targets.credentials",
    "TargetIdentityPolicy": "agentic_harness.control_plane.gateway.integrations.agentcore_identity",
    "TargetProtocol": "agentic_harness.control_plane.gateway.targets.types",
    "ToolMetadata": "agentic_harness.control_plane.gateway.targets.mcp.definition",
    "ToolScopePolicy": "agentic_harness.control_plane.gateway.targets.mcp.definition",
    "ToolTagMatchMode": "agentic_harness.control_plane.gateway.targets.mcp.definition",
    "invocation_envelope": "agentic_harness.control_plane.gateway.targets.common",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    """Resolve one public target symbol without eagerly loading all adapters."""

    try:
        module_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(name) from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value
