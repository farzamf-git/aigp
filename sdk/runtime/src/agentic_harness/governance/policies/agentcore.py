"""Compatibility exports for native AgentCore policy backends."""

from agentic_harness.governance.policies.backends.agentcore import control_plane as _control_plane
from agentic_harness.governance.policies.backends.agentcore.control_plane import (
    agentcore_client,
    ensure_cedar_policies,
    ensure_gateway_rate_limits,
    ensure_policies,
    ensure_policy_engine,
    generate_policy_assets,
    put_gateway_rate_limits,
)

_engine_scoped_policy_name = _control_plane._engine_scoped_policy_name
_key_scoped_policy_engine_name = _control_plane._key_scoped_policy_engine_name

__all__ = [
    "agentcore_client",
    "ensure_cedar_policies",
    "ensure_gateway_rate_limits",
    "ensure_policies",
    "ensure_policy_engine",
    "generate_policy_assets",
    "put_gateway_rate_limits",
]
