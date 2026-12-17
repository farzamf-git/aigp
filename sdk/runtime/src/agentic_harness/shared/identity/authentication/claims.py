"""Provider-neutral normalization of verified OIDC claims.

The caller must verify token signature, issuer, audience, time window, and
required scopes before invoking this module. Normalization deliberately returns
only bounded identity and authentication evidence; it never retains raw claims.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from json import JSONDecodeError
from typing import Any

from agentic_harness.shared.identity.authentication.models import (
    AuthenticationEvidence,
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.errors import AuthenticationError


def _hash_reference(value: object | None) -> str | None:
    if value is None or value == "":
        return None
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _first_present(claims: Mapping[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        value = claims.get(name)
        if value is not None and value != "":
            return value
    return None


def _string_values(value: Any, *, claim_name: str) -> tuple[str, ...]:
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return ()
        if normalized.startswith("[") or normalized.endswith("]"):
            if not (normalized.startswith("[") and normalized.endswith("]")):
                raise AuthenticationError(f"OIDC {claim_name} claim is invalid")
            try:
                decoded = json.loads(normalized)
            except JSONDecodeError:
                decoded = None
            if decoded is not None:
                if not isinstance(decoded, list) or not all(
                    isinstance(item, str) for item in decoded
                ):
                    raise AuthenticationError(f"OIDC {claim_name} claim is invalid")
                return tuple(decoded)

            # API Gateway HTTP API JWT authorizers serialize multi-valued
            # claims such as Cognito groups as an unquoted bracketed string
            # (for example ``[reviewer, operator]``). Normalize that transport
            # representation without retaining or trusting the raw claim.
            inner = normalized[1:-1].strip()
            if not inner:
                return ()
            values: list[str] = []
            for part in inner.split(","):
                item = part.strip()
                if len(item) >= 2 and item[0] == item[-1] and item[0] in {"'", '"'}:
                    item = item[1:-1].strip()
                if not item or "[" in item or "]" in item:
                    raise AuthenticationError(f"OIDC {claim_name} claim is invalid")
                values.append(item)
            return tuple(values)
        return tuple(part for part in normalized.replace(",", " ").split() if part)
    if isinstance(value, (list, tuple, set, frozenset)) and all(
        isinstance(item, str) for item in value
    ):
        return tuple(str(item) for item in value)
    raise AuthenticationError(f"OIDC {claim_name} claim is invalid")


def _timestamp(value: Any, *, claim_name: str) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), UTC)
    except (TypeError, ValueError, OSError) as exc:
        raise AuthenticationError(f"OIDC {claim_name} claim is invalid") from exc


class OidcClaimNormalizer:
    """Map Cognito, Entra ID, or generic OIDC claims into the shared model."""

    def __init__(
        self,
        *,
        provider_kind: IdentityProviderKind = IdentityProviderKind.GENERIC_OIDC,
        subject_claim: str | None = None,
        tenant_claim: str | None = None,
        roles_claim: str | None = None,
        auth_strength_claim: str | None = None,
        session_id_claim: str | None = None,
        authentication_event_claim: str | None = None,
    ) -> None:
        self.provider_kind = provider_kind
        self.subject_claim = subject_claim
        self.tenant_claim = tenant_claim
        self.roles_claim = roles_claim
        self.auth_strength_claim = auth_strength_claim
        self.session_id_claim = session_id_claim
        self.authentication_event_claim = authentication_event_claim

    def normalize(
        self,
        claims: Mapping[str, Any],
        *,
        principal_type: PrincipalType,
        issuer: str,
        client_id: str | None,
        audiences: tuple[str, ...],
        scopes: tuple[str, ...],
    ) -> PrincipalIdentity:
        """Return a PII-minimized principal and portable authentication evidence."""
        subject_claims = self._claim_candidates(
            self.subject_claim,
            entra=("oid", "sub"),
            cognito=("sub",),
            generic=("sub",),
        )
        raw_subject = _first_present(claims, subject_claims)
        if not isinstance(raw_subject, str):
            raise AuthenticationError("OIDC token has no valid immutable subject")

        tenant_claims = self._claim_candidates(
            self.tenant_claim,
            entra=("tid",),
            cognito=("custom:provider_tenant_id", "tenant_id"),
            generic=("tenant_id",),
        )
        raw_provider_tenant = _first_present(claims, tenant_claims)
        if raw_provider_tenant is not None and not isinstance(raw_provider_tenant, str):
            raise AuthenticationError("OIDC provider tenant claim is invalid")
        provider_tenant_id = raw_provider_tenant or None

        roles_claims = self._claim_candidates(
            self.roles_claim,
            entra=("roles",),
            cognito=("cognito:groups", "roles"),
            generic=("roles",),
        )
        roles = tuple(
            sorted(
                _string_values(
                    _first_present(claims, roles_claims),
                    claim_name="roles",
                )
            )
        )
        methods = tuple(
            sorted(_string_values(claims.get("amr"), claim_name="authentication methods"))
        )
        strength_claims = self._claim_candidates(
            self.auth_strength_claim,
            entra=("acr", "acrs"),
            cognito=("acr",),
            generic=("acr",),
        )
        raw_strength = _first_present(claims, strength_claims)
        if isinstance(raw_strength, (list, tuple)):
            auth_strength = ",".join(str(item) for item in raw_strength)
        elif raw_strength is None or isinstance(raw_strength, str):
            auth_strength = raw_strength
        else:
            raise AuthenticationError("OIDC authentication strength claim is invalid")
        auth_strength = auth_strength or (",".join(methods) if methods else None)

        session_claims = self._claim_candidates(
            self.session_id_claim,
            entra=("sid",),
            cognito=("origin_jti", "sid"),
            generic=("sid",),
        )
        event_claims = self._claim_candidates(
            self.authentication_event_claim,
            entra=(),
            cognito=(),
            generic=("auth_event_id",),
        )
        authenticated_at = _timestamp(
            claims.get("auth_time", claims.get("iat")),
            claim_name="authentication time",
        )
        expires_at = _timestamp(claims.get("exp"), claim_name="expiry")
        token_id_hash = _hash_reference(claims.get("jti"))
        session_id_hash = _hash_reference(_first_present(claims, session_claims))
        authentication_event_ref = _hash_reference(_first_present(claims, event_claims))

        subject_material = [issuer]
        if provider_tenant_id:
            subject_material.append(provider_tenant_id)
        subject_material.append(raw_subject)
        subject_key = hashlib.sha256("|".join(subject_material).encode("utf-8")).hexdigest()
        evidence = AuthenticationEvidence(
            provider_kind=self.provider_kind,
            issuer_id=issuer,
            provider_tenant_id=provider_tenant_id,
            client_id=client_id,
            audiences=tuple(sorted(audiences)),
            authentication_methods=methods,
            authentication_context=auth_strength,
            authenticated_at=authenticated_at,
            expires_at=expires_at,
            token_id_hash=token_id_hash,
            session_id_hash=session_id_hash,
            authentication_event_ref=authentication_event_ref,
        )
        return PrincipalIdentity(
            principal_type=principal_type,
            subject_key=subject_key,
            identity_provider=self.provider_kind,
            issuer_id=issuer,
            provider_tenant_id=provider_tenant_id,
            # Compatibility: existing consumers use tenant_id. Applications
            # should replace this with a server-side provider→security-domain
            # mapping before resource authorization.
            tenant_id=provider_tenant_id,
            client_id=client_id,
            scopes=tuple(sorted(scopes)),
            roles=roles,
            auth_method="oidc",
            auth_strength=auth_strength,
            authenticated_at=authenticated_at,
            expires_at=expires_at,
            token_id_hash=token_id_hash,
            session_id_hash=session_id_hash,
            authentication_event_ref=authentication_event_ref,
            authentication_evidence=evidence,
        )

    def _claim_candidates(
        self,
        configured: str | None,
        *,
        entra: tuple[str, ...],
        cognito: tuple[str, ...],
        generic: tuple[str, ...],
    ) -> tuple[str, ...]:
        if configured:
            return (configured,)
        if self.provider_kind == IdentityProviderKind.ENTRA_ID:
            return entra
        if self.provider_kind == IdentityProviderKind.COGNITO:
            return cognito
        return generic


class StaticSecurityDomainMapper:
    """Resolve verified provider tenants through a deployment-owned mapping.

    Mapping keys use ``<provider-kind>:<provider-tenant-id>`` so identifiers
    from different issuers can never collide accidentally. The mapped value is
    the host application's opaque security-domain/tenant identifier.
    """

    def __init__(
        self,
        mappings: Mapping[str, str],
        *,
        require_mapping: bool = True,
    ) -> None:
        self._mappings = dict(mappings)
        self._require_mapping = require_mapping

    def map_principal(self, principal: PrincipalIdentity) -> PrincipalIdentity:
        """Bind an authenticated principal to a trusted application domain."""
        if principal.identity_provider in {
            IdentityProviderKind.API_KEY,
            IdentityProviderKind.LOCAL,
        }:
            if not principal.tenant_id and self._require_mapping:
                raise AuthenticationError("local principal is not tenant-bound")
            return principal.model_copy(update={"security_domain_id": principal.tenant_id})

        provider_tenant = principal.provider_tenant_id
        provider = principal.identity_provider
        if provider is None or not provider_tenant:
            if self._require_mapping:
                raise AuthenticationError("OIDC principal has no provider tenant")
            return principal
        mapping_key = f"{provider.value}:{provider_tenant}"
        security_domain = self._mappings.get(mapping_key)
        if security_domain is None:
            if self._require_mapping:
                raise AuthenticationError("OIDC provider tenant is not mapped")
            security_domain = principal.tenant_id or provider_tenant
        return principal.model_copy(
            update={
                "security_domain_id": security_domain,
                "tenant_id": security_domain,
            }
        )
