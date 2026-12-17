"""Provider-neutral principal and authentication evidence models."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from agentic_harness.shared.contracts import ImmutableSchema


class PrincipalType(StrEnum):
    ANONYMOUS = "anonymous"
    HUMAN = "human"
    SERVICE = "service"
    WORKLOAD = "workload"


class IdentityProviderKind(StrEnum):
    """Normalized identity-provider families understood by the reusable core."""

    ANONYMOUS = "anonymous"
    API_KEY = "api_key"
    COGNITO = "cognito"
    ENTRA_ID = "entra_id"
    GENERIC_OIDC = "generic_oidc"
    AGENTCORE = "agentcore"
    AWS_IAM = "aws_iam"
    LOCAL = "local"


class AuthenticationEvidence(ImmutableSchema):
    """Privacy-safe authentication metadata, never tokens or raw claims."""

    provider_kind: IdentityProviderKind
    issuer_id: str
    provider_tenant_id: str | None = None
    client_id: str | None = None
    audiences: tuple[str, ...] = ()
    authentication_methods: tuple[str, ...] = ()
    authentication_context: str | None = None
    authenticated_at: datetime | None = None
    expires_at: datetime | None = None
    token_id_hash: str | None = None
    session_id_hash: str | None = None
    authentication_event_ref: str | None = None


class PrincipalIdentity(ImmutableSchema):
    """A normalized caller identity; never contains a bearer token or PII name."""

    principal_type: PrincipalType
    subject_key: str
    identity_provider: IdentityProviderKind | None = None
    issuer_id: str | None = None
    provider_tenant_id: str | None = None
    security_domain_id: str | None = None
    tenant_id: str | None = None
    client_id: str | None = None
    scopes: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    auth_method: str | None = None
    auth_strength: str | None = None
    authenticated_at: datetime | None = None
    expires_at: datetime | None = None
    token_id_hash: str | None = None
    session_id_hash: str | None = None
    authentication_event_ref: str | None = None
    authentication_evidence: AuthenticationEvidence | None = None

    @classmethod
    def anonymous(cls) -> PrincipalIdentity:
        return cls(
            principal_type=PrincipalType.ANONYMOUS,
            subject_key="anonymous",
            identity_provider=IdentityProviderKind.ANONYMOUS,
        )


__all__ = [
    "AuthenticationEvidence",
    "IdentityProviderKind",
    "PrincipalIdentity",
    "PrincipalType",
]
