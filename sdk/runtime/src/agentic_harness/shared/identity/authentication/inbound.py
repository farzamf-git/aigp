"""Framework-neutral inbound authentication helpers."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime

from agentic_harness.shared.identity.actors.models import WorkloadIdentity, WorkloadKind
from agentic_harness.shared.identity.authentication.models import (
    AuthenticationEvidence,
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.errors import AuthenticationError


def authenticate_api_key(
    provided: str | None,
    expected: str | None,
    *,
    subject_key: str = "shared-api-key",
    tenant_id: str | None = None,
) -> PrincipalIdentity:
    """Constant-time API-key authentication for local/transition deployments.

    ``tenant_id`` must come from trusted deployment configuration, never from a
    caller-controlled header. This lets an API-key principal participate in the
    same tenant-bound authorization policy as OIDC callers while the workload
    transitions to token-based identity.
    """
    if not expected:
        raise AuthenticationError("API-key authentication is not configured")
    if not provided or not hmac.compare_digest(provided, expected):
        raise AuthenticationError("invalid or missing API key")
    token_hash = hashlib.sha256(provided.encode("utf-8")).hexdigest()
    authenticated_at = datetime.now(UTC)
    evidence = AuthenticationEvidence(
        provider_kind=IdentityProviderKind.API_KEY,
        issuer_id="local-api-key",
        client_id=subject_key,
        authenticated_at=authenticated_at,
        token_id_hash=token_hash,
    )
    return PrincipalIdentity(
        principal_type=PrincipalType.SERVICE,
        subject_key=subject_key,
        identity_provider=IdentityProviderKind.API_KEY,
        issuer_id="local-api-key",
        tenant_id=tenant_id,
        client_id=subject_key,
        auth_method="api_key",
        authenticated_at=authenticated_at,
        token_id_hash=token_hash,
        authentication_evidence=evidence,
    )


def authenticate_workload(
    workload: WorkloadIdentity | None,
    *,
    allowed_workload_ids: tuple[str, ...],
    security_domain_id: str,
) -> PrincipalIdentity:
    """Bind an already-attested private workload as the service principal.

    The resolver that constructs ``WorkloadIdentity`` is the trust boundary.
    This function accepts only exact deployment-owned identifiers from that
    object; it must never receive caller-controlled headers as attestation.
    An empty allowlist is therefore a denial, not a wildcard.
    """
    if workload is None:
        raise AuthenticationError("authenticated workload is unavailable")
    if not security_domain_id:
        raise AuthenticationError("workload security domain is not configured")

    trusted_identifiers = {
        value
        for value in (
            workload.workload_id,
            workload.role_arn,
            workload.agentcore_workload_arn,
            workload.runtime_arn,
        )
        if value
    }
    if not allowed_workload_ids or trusted_identifiers.isdisjoint(allowed_workload_ids):
        raise AuthenticationError("workload is not allowlisted")

    if workload.kind == WorkloadKind.AGENTCORE:
        provider = IdentityProviderKind.AGENTCORE
        issuer_id = workload.agentcore_workload_arn or workload.runtime_arn or "agentcore"
    elif workload.kind == WorkloadKind.LOCAL:
        provider = IdentityProviderKind.LOCAL
        issuer_id = "local-workload"
    else:
        provider = IdentityProviderKind.AWS_IAM
        account = workload.account_id or "unknown-account"
        region = workload.region or "global"
        issuer_id = f"aws:{account}:{region}"

    subject_key = hashlib.sha256(f"{provider.value}:{workload.workload_id}".encode()).hexdigest()
    authenticated_at = datetime.now(UTC)
    evidence = AuthenticationEvidence(
        provider_kind=provider,
        issuer_id=issuer_id,
        client_id=workload.workload_id,
        authentication_methods=("workload_attestation",),
        authenticated_at=authenticated_at,
    )
    return PrincipalIdentity(
        principal_type=PrincipalType.SERVICE,
        subject_key=subject_key,
        identity_provider=provider,
        issuer_id=issuer_id,
        security_domain_id=security_domain_id,
        tenant_id=security_domain_id,
        client_id=workload.workload_id,
        auth_method="workload",
        authenticated_at=authenticated_at,
        authentication_evidence=evidence,
    )
