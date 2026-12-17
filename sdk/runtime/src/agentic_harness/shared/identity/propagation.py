"""Compatibility facade for bounded delegation propagation."""

from agentic_harness.shared.identity.delegation.propagation import (
    AGENTCORE_WAT_HEADER,
    ENVELOPE_HEADERS,
    POLICY_SESSION_HEADER,
    RUNTIME_APPLICATION_ID_HEADER,
    RUNTIME_AUTHORITY_ID_HEADER,
    RUNTIME_AUTHORITY_VERSION_HEADER,
    RUNTIME_CLIENT_ID_HEADER,
    RUNTIME_JOB_ID_HEADER,
    RUNTIME_POLICY_SESSION_HEADER,
    RUNTIME_USER_ID_HEADER,
    PropagationEnvelope,
    identity_from_headers,
    identity_from_payload,
    propagation_headers,
    propagation_payload,
)

__all__ = [
    "AGENTCORE_WAT_HEADER",
    "ENVELOPE_HEADERS",
    "POLICY_SESSION_HEADER",
    "RUNTIME_APPLICATION_ID_HEADER",
    "RUNTIME_AUTHORITY_ID_HEADER",
    "RUNTIME_AUTHORITY_VERSION_HEADER",
    "RUNTIME_CLIENT_ID_HEADER",
    "RUNTIME_JOB_ID_HEADER",
    "RUNTIME_POLICY_SESSION_HEADER",
    "RUNTIME_USER_ID_HEADER",
    "PropagationEnvelope",
    "identity_from_headers",
    "identity_from_payload",
    "propagation_headers",
    "propagation_payload",
]
