"""Authentication normalization and action/resource authorization."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import uuid4

from fastapi import HTTPException, Request, status

from agentic_harness.shared.identity import (
    AuthenticationError,
    AuthorizationRequest,
    DecisionEffect,
    IdentityContext,
    IdentityProviderKind,
    OidcClaimNormalizer,
    PrincipalIdentity,
    PrincipalType,
    StaticSecurityDomainMapper,
)
from agentic_harness.shared.identity.authentication.cognito import claim_values, gateway_group_claim

AUTH_MODE_ENV = "AIGP_CONSOLE_AUTH_MODE"
DEVELOPMENT_AUTH_MODE = "development"


def console_auth_mode(environ=None) -> str:
    """S4: the one reader of AIGP_CONSOLE_AUTH_MODE. Fail closed: no default, and development (header-trusted
    principals) is refused inside Lambda. check_cfn A1 proves every hosted function sets oidc."""
    environ = os.environ if environ is None else environ
    mode = environ.get(AUTH_MODE_ENV, "").strip()
    if not mode:
        raise RuntimeError(f"{AUTH_MODE_ENV} is not set; the Console API needs an explicit auth mode")
    if mode == DEVELOPMENT_AUTH_MODE and environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        raise RuntimeError(f"{AUTH_MODE_ENV}=development is refused inside Lambda")
    return mode


def development_auth(environ=None) -> bool:
    return console_auth_mode(environ) == DEVELOPMENT_AUTH_MODE


class ConsolePolicyAuthorizer(Protocol):
    def authorize(self, request: AuthorizationRequest): ...


@dataclass(frozen=True, slots=True)
class ConsolePrincipal:
    identity: PrincipalIdentity
    actions: frozenset[str]
    scope_refs: frozenset[str]
    policy_authorizer: ConsolePolicyAuthorizer | None = None
    action_scope_refs: dict[str, frozenset[str]] | None = None

    def require(self, action: str, scope_ref: str | None = None) -> str:
        if action not in self.actions and "*" not in self.actions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "action_denied", "message": f"{action} is not permitted"},
            )
        if (
            scope_ref is not None
            and scope_ref not in self.scope_refs
            and "*" not in self.scope_refs
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "scope_denied", "message": "resource scope is not permitted"},
            )
        if (
            scope_ref is not None
            and self.action_scope_refs is not None
            and scope_ref not in self.action_scope_refs.get(action, frozenset())
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "scope_denied", "message": "action is not permitted in this scope"},
            )
        decision_id = str(uuid4())
        if self.policy_authorizer is not None:
            decision = self.policy_authorizer.authorize(
                AuthorizationRequest(
                    context=IdentityContext(principal=self.identity),
                    action=action,
                    resource_type="ConsoleScope",
                    resource_id=scope_ref or "global",
                )
            )
            decision_id = decision.decision_id
            if decision.effect is not DecisionEffect.ALLOW:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "policy_denied",
                        "message": "Console policy denied the requested action",
                        "decision_ref": f"authorization:{decision_id}",
                    },
                )
        return f"authorization:{decision_id}"


class DevelopmentPrincipalResolver:
    """Explicit local resolver; hosted deployments replace this with Identity capability OIDC."""

    async def __call__(
        self,
        *,
        subject: str = "local-operator",
        actions: str = "*",
        scopes: str = "*",
    ) -> ConsolePrincipal:
        identity = PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key=subject,
            identity_provider="local",
            security_domain_id="security-domain:local",
            scopes=tuple(item for item in actions.split(",") if item),
        )
        return ConsolePrincipal(
            identity=identity,
            actions=frozenset(item.strip() for item in actions.split(",") if item.strip()),
            scope_refs=frozenset(item.strip() for item in scopes.split(",") if item.strip()),
        )


def _json_mapping(name: str) -> dict[str, Any]:
    from aigp_console_api.authorization_configuration import authorization_mapping

    approved = authorization_mapping(name)
    if approved is not None:
        return approved
    raw = os.getenv(name, "{}")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{name} must contain valid JSON") from error
    if not isinstance(value, dict):
        raise RuntimeError(f"{name} must contain a JSON object")
    return value


def _gateway_claims(request: Request) -> dict[str, Any]:
    event = request.scope.get("aws.event")
    if not isinstance(event, dict):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "verified gateway claims missing")
    request_context = event.get("requestContext", {})
    authorizer = request_context.get("authorizer", {})
    claims = authorizer.get("jwt", {}).get("claims")
    if not isinstance(claims, dict):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "verified JWT claims missing")
    return claims


_claim_values = claim_values


def _policy_authorizer() -> ConsolePolicyAuthorizer | None:
    policy_store_id = os.getenv("AIGP_CONSOLE_AVP_POLICY_STORE_ID")
    if not policy_store_id:
        return None
    from agentic_harness.shared.identity.aws.verified_permissions import (
        VerifiedPermissionsAuthorizer,
    )

    return VerifiedPermissionsAuthorizer(policy_store_id)


async def resolve_principal(
    request: Request,
) -> ConsolePrincipal:
    """Use explicit local headers only in development; hosted mode consumes verified JWT claims."""

    if development_auth():
        return await DevelopmentPrincipalResolver()(
            subject=request.headers.get("x-aigp-subject", "local-operator"),
            actions=request.headers.get("x-aigp-actions", "*"),
            scopes=request.headers.get("x-aigp-scopes", "*"),
        )

    claims = _gateway_claims(request)
    provider_kind = IdentityProviderKind(
        os.getenv("AIGP_CONSOLE_IDENTITY_PROVIDER", IdentityProviderKind.GENERIC_OIDC.value)
    )
    if provider_kind is IdentityProviderKind.COGNITO and claims.get("token_use") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "An access token is required.")
    issuer = str(claims.get("iss") or os.environ["AIGP_CONSOLE_JWT_ISSUER"])
    audiences = _claim_values(claims.get("aud"))
    client_id = str(claims.get("client_id") or claims.get("azp") or "") or None
    scopes = _claim_values(claims.get("scope"))
    # A shared issuer may serve several applications. Bind application-owned
    # tenant/group grants to this exact verified issuer and client, never headers.
    issuer_tenant = os.getenv("AIGP_CONSOLE_ISSUER_TENANT_ID")
    if issuer_tenant:
        trusted_clients = _claim_values(os.environ["AIGP_CONSOLE_JWT_AUDIENCE"])
        if (
            claims.get("iss") != os.environ["AIGP_CONSOLE_JWT_ISSUER"]
            or not client_id
            or client_id not in trusted_clients
            or os.environ["AIGP_CONSOLE_REQUIRED_OAUTH_SCOPE"] not in scopes
        ):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Shared identity binding mismatch.")
        claims = {**claims, "tenant_id": issuer_tenant, "custom:provider_tenant_id": issuer_tenant}
    try:
        if provider_kind is IdentityProviderKind.COGNITO and "cognito:groups" in claims:
            claims = {**claims, "cognito:groups": gateway_group_claim(claims["cognito:groups"])}
        principal = OidcClaimNormalizer(provider_kind=provider_kind).normalize(
            claims,
            principal_type=PrincipalType.HUMAN,
            issuer=issuer,
            client_id=client_id,
            audiences=audiences,
            scopes=scopes,
        )
        principal = StaticSecurityDomainMapper(
            {
                str(key): str(value)
                for key, value in _json_mapping("AIGP_CONSOLE_PROVIDER_TENANT_MAPPINGS").items()
            },
            require_mapping=True,
        ).map_principal(principal)
    except AuthenticationError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "identity_claims_invalid",
                "message": "verified JWT claims do not satisfy identity requirements",
            },
        ) from error
    role_actions = _json_mapping("AIGP_CONSOLE_ROLE_ACTIONS")
    actions = {str(action) for role in principal.roles for action in role_actions.get(role, ())}
    scope_claim = os.getenv("AIGP_CONSOLE_SCOPE_CLAIM", "aigp:scope_refs")
    group_scopes = _json_mapping("AIGP_CONSOLE_GROUP_SCOPES")
    from aigp_console_api.authorization_configuration import load_authorization_configuration

    explicit_group_grants = bool(group_scopes) or load_authorization_configuration() is not None
    if explicit_group_grants and not issuer_tenant:
        raise RuntimeError("Verified group scope grants require an explicit issuer/client binding")
    for granted_scopes in group_scopes.values():
        if not isinstance(granted_scopes, list) or not all(
            isinstance(scope, str) and scope and scope != "*" for scope in granted_scopes
        ):
            raise RuntimeError("Group scopes must be lists of explicit resource scope references")
    records = getattr(getattr(request.scope.get("app"), "state", None), "use_case_records", None)
    if explicit_group_grants and records is not None:  # T8.5b: each use case's grants, from its registry record
        group_scopes = {group: [*group_scopes.get(group, ()), *scopes]
                        for group, scopes in {**dict.fromkeys(group_scopes, []), **records.group_scopes()}.items()}
    scope_refs = (
        frozenset(scope for role in principal.roles for scope in group_scopes.get(role, ()))
        if explicit_group_grants
        else frozenset(_claim_values(claims.get(scope_claim)))
    )
    return ConsolePrincipal(
        identity=principal,
        actions=frozenset(actions),
        scope_refs=scope_refs,
        policy_authorizer=_policy_authorizer(),
        action_scope_refs=(
            {
                action: frozenset(
                    scope
                    for role in principal.roles
                    if action in role_actions.get(role, ())
                    for scope in group_scopes.get(role, ())
                )
                for action in actions
            }
            if explicit_group_grants else None
        ),
    )


__all__ = [
    "AUTH_MODE_ENV",
    "ConsolePrincipal",
    "console_auth_mode",
    "development_auth",
    "DevelopmentPrincipalResolver",
    "ConsolePolicyAuthorizer",
    "resolve_principal",
]
