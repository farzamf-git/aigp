"""AgentCore-native identity/session integration without handling the opaque WAT."""

from __future__ import annotations

from agentic_harness.shared.identity.actors.models import AgentIdentity, WorkloadIdentity
from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.delegation.propagation import (
    identity_from_headers,
    propagation_headers,
)


def outbound_agentcore_headers(identity: IdentityContext | None) -> dict[str, str]:
    """Return policy-session and safe Runtime custom headers for signed requests."""
    return propagation_headers(identity)


def identity_from_agentcore_context(
    request_context,
    *,
    agent: AgentIdentity | None = None,
    workload: WorkloadIdentity | None = None,
) -> IdentityContext | None:
    """Restore safe references from AgentCore RequestContext headers.

    AgentCore's internal WAT is intentionally ignored; Runtime/Gateway manage it.
    """
    headers = getattr(request_context, "request_headers", None) if request_context else None
    request_id = getattr(request_context, "request_id", None) if request_context else None
    base = IdentityContext(agent=agent, workload=workload, request_id=request_id)
    return identity_from_headers(headers, base=base)
