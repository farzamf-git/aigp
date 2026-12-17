"""Trusted restoration of delegated identity from durable RunAuthority state."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from agentic_harness.shared.identity.authentication.models import (
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.delegation.models import AuthorityStatus, RunAuthority
from agentic_harness.shared.identity.delegation.ports import RunAuthorityStore
from agentic_harness.shared.identity.errors import AuthorityResolutionError

AuthorityPrincipalFactory = Callable[[RunAuthority], PrincipalIdentity]


def delegated_authority_principal(authority: RunAuthority) -> PrincipalIdentity:
    """Project one trusted authority into a privacy-safe delegated principal."""

    return PrincipalIdentity(
        principal_type=PrincipalType.SERVICE,
        subject_key=authority.initiating_principal_key,
        identity_provider=IdentityProviderKind.AGENTCORE,
        issuer_id="urn:agentic:run-authority",
        security_domain_id=authority.tenant_id,
        tenant_id=authority.tenant_id,
        auth_method="run-authority",
        auth_strength="delegated",
    )


class AuthorityIdentityResolver:
    """Restore caller ownership only from an exact trusted authority record.

    Propagated job references are routing hints, never principal evidence. The
    receiving workload first authenticates itself, then this resolver reloads
    the server-side authority and validates every propagated binding before
    projecting the initiating principal.
    """

    def __init__(
        self,
        store: RunAuthorityStore,
        *,
        principal_factory: AuthorityPrincipalFactory = delegated_authority_principal,
        require_authority: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._principal_factory = principal_factory
        self._require_authority = require_authority
        self._clock = clock

    def resolve(self, identity: IdentityContext | None) -> IdentityContext | None:
        """Return identity with restored ownership or fail on a mismatched binding."""

        if identity is None or identity.principal is not None or identity.job is None:
            return identity
        job = identity.job
        if not job.authority_id:
            if self._require_authority:
                raise AuthorityResolutionError("delegated job is missing an authority reference")
            return identity

        # Always read the latest immutable successor. Loading the propagated
        # version directly could revive an older ACTIVE record after a newer
        # revocation or scope change was appended.
        authority = self._store.get(job.authority_id)
        if authority is None:
            if self._require_authority:
                raise AuthorityResolutionError("delegated authority could not be resolved")
            return identity
        if authority.job_id != job.job_id:
            raise AuthorityResolutionError("delegated authority job does not match runtime job")
        if job.application_id and authority.application_id != job.application_id:
            raise AuthorityResolutionError(
                "delegated authority application does not match runtime application"
            )
        if (
            job.authority_version is not None
            and authority.authority_version != job.authority_version
        ):
            raise AuthorityResolutionError(
                "delegated authority version does not match runtime authority version"
            )
        now = self._clock()
        if (
            authority.status is not AuthorityStatus.ACTIVE
            or now < authority.not_before
            or now >= authority.expires_at
        ):
            raise AuthorityResolutionError("delegated authority is not active")

        return identity.model_copy(update={"principal": self._principal_factory(authority)})


__all__ = [
    "AuthorityIdentityResolver",
    "AuthorityPrincipalFactory",
    "delegated_authority_principal",
]
