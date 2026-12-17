"""OIDC access-token verification with discovery/JWKS caching and safe claim mapping."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from functools import cached_property
from typing import Any
from urllib.request import Request, urlopen

from agentic_harness.shared.identity.audit.models import AuditEvent
from agentic_harness.shared.identity.audit.ports import AuditSink, MetricSink
from agentic_harness.shared.identity.audit.telemetry import current_trace_ids
from agentic_harness.shared.identity.authentication.claims import OidcClaimNormalizer
from agentic_harness.shared.identity.authentication.models import (
    IdentityProviderKind,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.authorization.service import NullAuditSink, NullMetricSink
from agentic_harness.shared.identity.errors import AuthenticationError

DiscoveryLoader = Callable[[str, float], Mapping[str, Any]]
JwksClientFactory = Callable[[str], Any]


class OidcTokenVerifier:
    """Verify signed JWT access tokens and map only approved normalized claims."""

    def __init__(
        self,
        *,
        discovery_url: str,
        allowed_audiences: tuple[str, ...],
        allowed_clients: tuple[str, ...] = (),
        allowed_provider_tenants: tuple[str, ...] = (),
        allowed_algorithms: tuple[str, ...] = ("RS256", "ES256"),
        require_audience: bool = True,
        allowed_scopes: tuple[str, ...] = (),
        accepted_scopes_any: tuple[str, ...] = (),
        required_scopes_all: tuple[str, ...] = (),
        provider_kind: IdentityProviderKind = IdentityProviderKind.GENERIC_OIDC,
        subject_claim: str | None = None,
        tenant_claim: str | None = None,
        roles_claim: str | None = None,
        principal_type_claim: str = "principal_type",
        auth_strength_claim: str | None = None,
        session_id_claim: str | None = None,
        authentication_event_claim: str | None = None,
        human_principal_values: tuple[str, ...] = ("human", "user"),
        service_principal_values: tuple[str, ...] = (
            "application",
            "client",
            "machine",
            "service",
        ),
        timeout_seconds: float = 3.0,
        discovery_loader: DiscoveryLoader | None = None,
        jwks_client_factory: JwksClientFactory | None = None,
        metric_sink: MetricSink | None = None,
        audit_sink: AuditSink | None = None,
        audit_required: bool = True,
    ) -> None:
        if not discovery_url.endswith("/.well-known/openid-configuration"):
            raise ValueError("OIDC discovery URL must end in /.well-known/openid-configuration")
        if not allowed_audiences:
            raise ValueError("at least one allowed OIDC audience is required")
        if not allowed_algorithms:
            raise ValueError("at least one allowed OIDC signing algorithm is required")
        if allowed_scopes and accepted_scopes_any:
            raise ValueError("use allowed_scopes or accepted_scopes_any, not both")
        if not require_audience and not allowed_clients:
            # Without an audience claim the client id is the only binding to the
            # intended relying party; requiring it keeps the check fail-closed.
            raise ValueError("require_audience=False requires at least one allowed_clients entry")
        self.discovery_url = discovery_url
        self.allowed_audiences = allowed_audiences
        self.allowed_clients = allowed_clients
        self.allowed_provider_tenants = frozenset(allowed_provider_tenants)
        self.allowed_algorithms = allowed_algorithms
        # Amazon Cognito (and some other providers) omit ``aud`` from access
        # tokens, expressing the audience via ``client_id`` + ``scope`` instead.
        # ``require_audience=False`` accepts those tokens but then mandates a
        # matching ``allowed_clients`` entry as the audience substitute.
        self.require_audience = require_audience
        # ``allowed_scopes`` remains a compatibility alias with the historical
        # any-of behavior. New callers should use the explicitly named setting.
        self.accepted_scopes_any = frozenset(accepted_scopes_any or allowed_scopes)
        self.allowed_scopes = self.accepted_scopes_any
        self.required_scopes_all = frozenset(required_scopes_all)
        self.provider_kind = IdentityProviderKind(provider_kind)
        self.subject_claim = subject_claim
        self.tenant_claim = tenant_claim
        self.roles_claim = roles_claim
        self.principal_type_claim = principal_type_claim
        self.auth_strength_claim = auth_strength_claim
        self.session_id_claim = session_id_claim
        self.authentication_event_claim = authentication_event_claim
        self.human_principal_values = frozenset(
            value.casefold() for value in human_principal_values
        )
        self.service_principal_values = frozenset(
            value.casefold() for value in service_principal_values
        )
        self.timeout_seconds = timeout_seconds
        self._claim_normalizer = OidcClaimNormalizer(
            provider_kind=self.provider_kind,
            subject_claim=subject_claim,
            tenant_claim=tenant_claim,
            roles_claim=roles_claim,
            auth_strength_claim=auth_strength_claim,
            session_id_claim=session_id_claim,
            authentication_event_claim=authentication_event_claim,
        )
        self._discovery_loader = discovery_loader
        self._jwks_client_factory = jwks_client_factory
        self._metric_sink = metric_sink or NullMetricSink()
        self._audit_sink = audit_sink or NullAuditSink()
        self._audit_required = audit_required

    def _audit_authentication(
        self,
        *,
        outcome: str,
        reason: str,
        principal: PrincipalIdentity | None = None,
    ) -> None:
        """Write bounded authentication evidence without token or claim payloads."""

        trace_id, span_id = current_trace_ids()
        try:
            self._audit_sink.write(
                AuditEvent(
                    event_type="authentication_decision",
                    principal_key=principal.subject_key if principal else None,
                    principal_type=(
                        principal.principal_type.value if principal is not None else None
                    ),
                    action="identity:authenticate",
                    resource_type="OIDCIssuer",
                    resource_key=hashlib.sha256(self.discovery_url.encode()).hexdigest()[:32],
                    outcome=outcome,
                    reason_class=reason,
                    trace_id=trace_id,
                    span_id=span_id,
                    attributes={
                        "auth_method": "oidc",
                        "scope_count": len(principal.scopes) if principal else 0,
                    },
                )
            )
        except Exception as exc:
            if self._audit_required:
                raise AuthenticationError("OIDC authentication audit failed") from exc

    def _fail(self, reason: str, message: str, *, cause: Exception | None = None) -> None:
        """Emit a TokenProviderFailure signal, then raise AuthenticationError.

        Publishes the bounded ``reason`` dimension so token/provider verification
        failures (discovery outage, bad signature, wrong audience, missing scope)
        are observable for the TokenProviderFailure alarm without leaking token
        contents. Always raises; declared to return ``None`` for call-site clarity.
        """
        self._metric_sink.emit("TokenProviderFailure", dimensions={"reason": reason})
        self._audit_authentication(outcome="DENY", reason=reason)
        raise AuthenticationError(message) from cause

    @cached_property
    def discovery(self) -> Mapping[str, Any]:
        try:
            if self._discovery_loader is not None:
                data = self._discovery_loader(self.discovery_url, self.timeout_seconds)
            else:
                data = self._load_discovery(self.discovery_url, self.timeout_seconds)
        except Exception as exc:
            self._fail("discovery_failed", "OIDC discovery failed", cause=exc)
        if not data.get("issuer") or not data.get("jwks_uri"):
            self._fail("discovery_incomplete", "OIDC discovery omitted issuer or jwks_uri")
        return data

    @staticmethod
    def _load_discovery(url: str, timeout_seconds: float) -> Mapping[str, Any]:
        request = Request(url, headers={"Accept": "application/json"})
        with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
            data = json.loads(response.read())
        if not isinstance(data, dict):
            raise ValueError("OIDC discovery response must be an object")
        return data

    @cached_property
    def jwks_client(self):
        if self._jwks_client_factory is not None:
            return self._jwks_client_factory(str(self.discovery["jwks_uri"]))

        import jwt

        return jwt.PyJWKClient(self.discovery["jwks_uri"], cache_jwk_set=True, lifespan=300)

    def verify(self, token: str) -> PrincipalIdentity:
        """Verify signature/time/issuer/audience/client/scopes; return safe identity."""
        import jwt

        required = ["exp", "iat", "iss", "sub"]
        decode_kwargs: dict[str, Any] = {
            "algorithms": self.allowed_algorithms,
            "issuer": self.discovery["issuer"],
            "leeway": 30,
        }
        if self.require_audience:
            required.append("aud")
            decode_kwargs["audience"] = list(self.allowed_audiences)
        else:
            # No audience claim expected; skip PyJWT's audience verification but
            # still fail closed on any other signature/time/issuer problem.
            decode_kwargs["options"] = {"verify_aud": False}
        try:
            signing_key = self.jwks_client.get_signing_key_from_jwt(token).key
            merged_options = {"require": required, **decode_kwargs.pop("options", {})}
            claims = jwt.decode(
                token,
                signing_key,
                options=merged_options,
                **decode_kwargs,
            )
        except Exception as exc:
            self._fail("invalid_token", "invalid OIDC access token", cause=exc)

        token_use = claims.get("token_use")
        if token_use and token_use != "access":
            self._fail("wrong_token_use", "OIDC token is not an access token")
        # When ``aud`` is present but not verified above, enforce it here.
        if not self.require_audience and claims.get("aud"):
            token_auds = claims["aud"]
            token_auds = (token_auds,) if isinstance(token_auds, str) else tuple(token_auds)
            if not set(token_auds).intersection(self.allowed_audiences):
                self._fail("audience_not_allowed", "OIDC token audience is not allowed")
        client_id = str(claims.get("client_id") or claims.get("azp") or "")
        if not self.require_audience and not client_id:
            self._fail("client_missing", "OIDC token without aud must carry a client id")
        if self.allowed_clients and client_id not in self.allowed_clients:
            self._fail("client_not_allowed", "OIDC client is not allowed")
        raw_scope = claims.get("scope") or claims.get("scp") or ""
        try:
            scopes = self._normalize_scopes(raw_scope)
        except AuthenticationError as exc:
            self._fail("invalid_scope_claim", "OIDC token has an invalid scope claim", cause=exc)
        if self.accepted_scopes_any and not scopes.intersection(self.accepted_scopes_any):
            self._fail("no_accepted_scope", "OIDC token has no accepted scope")
        missing_required_scopes = self.required_scopes_all.difference(scopes)
        if missing_required_scopes:
            self._fail("missing_required_scope", "OIDC token is missing required scopes")

        try:
            principal_type = self._classify_principal(claims)
        except AuthenticationError as exc:
            self._fail(
                "invalid_principal_type",
                "OIDC principal type classification failed",
                cause=exc,
            )
        raw_audiences = claims.get("aud") or ()
        if isinstance(raw_audiences, str):
            audiences = (raw_audiences,)
        elif isinstance(raw_audiences, (list, tuple)) and all(
            isinstance(audience, str) for audience in raw_audiences
        ):
            audiences = tuple(raw_audiences)
        else:
            self._fail("invalid_audience_claim", "OIDC token audience is invalid")
        try:
            principal = self._claim_normalizer.normalize(
                claims,
                principal_type=principal_type,
                issuer=str(claims["iss"]),
                client_id=client_id or None,
                audiences=audiences,
                scopes=tuple(sorted(scopes)),
            )
        except AuthenticationError as exc:
            self._fail(
                "invalid_identity_claims",
                "OIDC identity claims could not be normalized",
                cause=exc,
            )
        if (
            self.allowed_provider_tenants
            and principal.provider_tenant_id not in self.allowed_provider_tenants
        ):
            self._fail(
                "provider_tenant_not_allowed",
                "OIDC provider tenant is not allowed",
            )
        self._metric_sink.emit(
            "TokenVerificationSuccess",
            dimensions={
                "auth_method": "oidc",
                "principal_type": principal.principal_type.value,
            },
        )
        self._audit_authentication(
            outcome="ALLOW",
            reason="verified_oidc_token",
            principal=principal,
        )
        return principal

    @staticmethod
    def _normalize_scopes(raw_scope: Any) -> set[str]:
        if isinstance(raw_scope, str):
            return set(raw_scope.split())
        if isinstance(raw_scope, (list, tuple, set, frozenset)) and all(
            isinstance(scope, str) for scope in raw_scope
        ):
            return set(raw_scope)
        raise AuthenticationError("OIDC token has an invalid scope claim")

    def _classify_principal(self, claims: Mapping[str, Any]) -> PrincipalType:
        raw_principal_type = claims.get(self.principal_type_claim)
        if raw_principal_type is not None:
            if not isinstance(raw_principal_type, str):
                raise AuthenticationError("OIDC principal type claim is invalid")
            normalized_type = raw_principal_type.casefold()
            if normalized_type in self.human_principal_values:
                return PrincipalType.HUMAN
            if normalized_type in self.service_principal_values:
                return PrincipalType.SERVICE
            raise AuthenticationError("OIDC principal type is not supported")

        grant_type = claims.get("grant_type") or claims.get("gty")
        if isinstance(grant_type, str) and grant_type.casefold().replace("_", "-") == (
            "client-credentials"
        ):
            return PrincipalType.SERVICE

        # Most interactive providers do not emit Cognito's username claims.
        # Service classification therefore requires an explicit trusted signal.
        return PrincipalType.HUMAN
