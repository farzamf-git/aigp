"""Compatibility imports for Gateway target definitions."""

from agentic_harness.control_plane.gateway.targets import (
    ApiGatewayTargetDefinition,
    GatewayTargetDefinition,
    InferenceTargetDefinition,
    InvocationPolicy,
    McpTargetDefinition,
    OAuthFlow,
    RuntimeTargetDefinition,
    TargetAuthentication,
    TargetAuthorizationMode,
    TargetCredentialPolicy,
    TargetIdentityPolicy,
    TargetProtocol,
    ToolMetadata,
    ToolScopePolicy,
    ToolTagMatchMode,
    invocation_envelope,
)

__all__ = [
    "ApiGatewayTargetDefinition",
    "GatewayTargetDefinition",
    "InferenceTargetDefinition",
    "InvocationPolicy",
    "McpTargetDefinition",
    "OAuthFlow",
    "RuntimeTargetDefinition",
    "TargetAuthentication",
    "TargetAuthorizationMode",
    "TargetCredentialPolicy",
    "TargetIdentityPolicy",
    "TargetProtocol",
    "ToolMetadata",
    "ToolScopePolicy",
    "ToolTagMatchMode",
    "invocation_envelope",
]
