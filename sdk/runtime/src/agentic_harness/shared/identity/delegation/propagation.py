"""Safe reference propagation for AgentCore, Temporal, queues, and HTTP hops."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict

from agentic_harness.shared.contracts.headers import POLICY_SESSION_HEADER  # owner; re-exported
from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.delegation.models import JobIdentity
from agentic_harness.shared.identity.errors import PropagationError

RUNTIME_POLICY_SESSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Policy-Session-Id"
RUNTIME_AUTHORITY_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Authority-Id"
RUNTIME_AUTHORITY_VERSION_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Authority-Version"
RUNTIME_JOB_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Job-Id"
RUNTIME_APPLICATION_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Application-Id"
RUNTIME_USER_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-User-Id"
RUNTIME_CLIENT_ID_HEADER = "X-Amzn-Bedrock-AgentCore-Runtime-Custom-Client-Id"
# The request envelope every Runtime allowlist and Gateway target forwards (kit templates and DR21 preflight).
ENVELOPE_HEADERS = (
    RUNTIME_POLICY_SESSION_HEADER,
    RUNTIME_USER_ID_HEADER,
    RUNTIME_CLIENT_ID_HEADER,
    RUNTIME_JOB_ID_HEADER,
    "traceparent",
    "baggage",
)
# Service-managed: application code must never read, set, log, or forward it.
AGENTCORE_WAT_HEADER = "x-amz-bedrock-agentcore-identity-wat"


class PropagationEnvelope(BaseModel):
    """Only opaque job/authority references safe for durable propagation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    job_id: str
    application_id: str | None = None
    authority_id: str | None = None
    authority_version: int | None = None
    policy_session_id: str

    @classmethod
    def from_identity(cls, identity: IdentityContext) -> PropagationEnvelope | None:
        if identity.job is None:
            return None
        return cls(**identity.job.model_dump())

    def to_job_identity(self) -> JobIdentity:
        return JobIdentity(**self.model_dump())


def propagation_headers(identity: IdentityContext | None) -> dict[str, str]:
    """Build signed Gateway/Runtime headers; never emit user claims or WAT."""
    if identity is None or identity.job is None:
        return {}
    job = identity.job
    headers = {
        RUNTIME_POLICY_SESSION_HEADER: job.policy_session_id,
        RUNTIME_JOB_ID_HEADER: job.job_id,
    }
    if job.application_id:
        headers[RUNTIME_APPLICATION_ID_HEADER] = job.application_id
    if job.authority_id:
        headers[RUNTIME_AUTHORITY_ID_HEADER] = job.authority_id
    if job.authority_version is not None:
        headers[RUNTIME_AUTHORITY_VERSION_HEADER] = str(job.authority_version)
    return headers


def identity_from_headers(
    headers: Mapping[str, str] | None,
    *,
    base: IdentityContext | None = None,
) -> IdentityContext | None:
    """Restore safe job references from a case-insensitive header mapping."""
    normalized = {str(key).lower(): str(value) for key, value in (headers or {}).items()}
    if AGENTCORE_WAT_HEADER in normalized:
        # Ignore the opaque service-managed token by design.
        normalized.pop(AGENTCORE_WAT_HEADER, None)
    job_id = normalized.get(RUNTIME_JOB_ID_HEADER.lower())
    policy_session_id = normalized.get(RUNTIME_POLICY_SESSION_HEADER.lower()) or normalized.get(
        POLICY_SESSION_HEADER.lower()
    )
    if not job_id:
        return base
    if not policy_session_id:
        raise PropagationError("job identity header is missing policy session id")
    raw_version = normalized.get(RUNTIME_AUTHORITY_VERSION_HEADER.lower())
    try:
        version = int(raw_version) if raw_version else None
    except ValueError as exc:
        raise PropagationError("authority version header must be an integer") from exc
    job = JobIdentity(
        job_id=job_id,
        application_id=normalized.get(RUNTIME_APPLICATION_ID_HEADER.lower()),
        authority_id=normalized.get(RUNTIME_AUTHORITY_ID_HEADER.lower()),
        authority_version=version,
        policy_session_id=policy_session_id,
    )
    return (base or IdentityContext()).with_job(job)


def propagation_payload(identity: IdentityContext | None) -> dict | None:
    envelope = PropagationEnvelope.from_identity(identity) if identity else None
    return envelope.model_dump(mode="json") if envelope else None


def identity_from_payload(
    payload: Mapping | None, *, base: IdentityContext | None = None
) -> IdentityContext | None:
    if not payload:
        return base
    envelope = PropagationEnvelope.model_validate(dict(payload))
    return (base or IdentityContext()).with_job(envelope.to_job_identity())
