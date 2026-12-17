"""Compatibility facade for OIDC claim normalization."""

from agentic_harness.shared.identity.authentication.claims import (
    OidcClaimNormalizer,
    StaticSecurityDomainMapper,
)

__all__ = ["OidcClaimNormalizer", "StaticSecurityDomainMapper"]
