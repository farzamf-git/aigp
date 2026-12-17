"""Ports for provider-neutral principal authentication and normalization."""

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from agentic_harness.shared.identity.authentication.models import (
    AuthenticationEvidence,
    PrincipalIdentity,
)


@runtime_checkable
class PrincipalAuthenticator(Protocol):
    """Authenticate one credential without exposing it beyond the adapter."""

    def authenticate(self, credential: str) -> PrincipalIdentity:
        """Return a normalized principal or raise AuthenticationError."""


@runtime_checkable
class PrincipalMapper(Protocol):
    """Map verified provider evidence and bounded claims into a principal."""

    def map_principal(
        self,
        evidence: AuthenticationEvidence,
        verified_claims: Mapping[str, Any],
    ) -> PrincipalIdentity:
        """Return an application-neutral normalized principal."""


@runtime_checkable
class SecurityDomainMapper(Protocol):
    """Map an external provider tenant into a host-owned security domain."""

    def map_principal(self, principal: PrincipalIdentity) -> PrincipalIdentity:
        """Return the principal bound to an application security domain."""


__all__ = ["PrincipalAuthenticator", "PrincipalMapper", "SecurityDomainMapper"]
