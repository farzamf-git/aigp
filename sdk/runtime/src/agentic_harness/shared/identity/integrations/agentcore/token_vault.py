"""AgentCore Identity Token Vault: workload identities + OAuth2 OBO exchange.

Thin, injectable wrappers over the AgentCore Identity control plane
(``bedrock-agentcore-control``) and data plane (``bedrock-agentcore``) for the
on-behalf-of (OBO) token-exchange building blocks:

* :class:`WorkloadIdentityManager` — register/read/delete a **workload identity**
  (the agent's own identity in the Token Vault) and mint a **workload access
  token**, either standalone or bound to an inbound user JWT
  (``GetWorkloadAccessTokenForJWT``) — the subject-token leg of OBO.
* :class:`Oauth2CredentialProviderManager` — register/read/delete a scoped
  **OAuth2 credential provider** (e.g. a Cognito/OIDC issuer) and perform the
  **OBO token exchange** (``GetResourceOauth2Token``) that returns a downstream
  resource access token for the workload acting on behalf of the user.

Design mirrors the other ``agentic_harness.shared.identity.aws`` adapters: construction is
lazy and injectable via :class:`AwsClientOptions` (or an explicit client), so
importing this module never touches AWS and unit tests pass fakes. The
human-consent (3LO) browser callback is intentionally out of scope here: this
seam covers the machine-to-machine 2LO/OBO exchange and the provider config
that a 3LO flow would also use.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from urllib.parse import urlparse

from agentic_harness.shared.identity.audit.models import AuditEvent
from agentic_harness.shared.identity.audit.ports import AuditSink, MetricSink
from agentic_harness.shared.identity.audit.telemetry import current_trace_ids
from agentic_harness.shared.identity.authorization.service import NullAuditSink, NullMetricSink
from agentic_harness.shared.identity.credentials.models import (
    OutboundWebIdentityToken,
    ResourceOauth2Token,
    WorkloadAccessToken,
)
from agentic_harness.shared.identity.errors import AuthenticationError
from agentic_harness.shared.identity.integrations.agentcore.private_key_jwt import (
    PrivateKeyJwtConfiguration,
)
from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions

# The AgentCore Identity default token vault id.
DEFAULT_TOKEN_VAULT_ID = "default"


class _TokenTransportRecorder:
    """Emit bounded token-transport evidence without credential material."""

    def __init__(
        self,
        *,
        audit_sink: AuditSink | None,
        metric_sink: MetricSink | None,
    ) -> None:
        self._audit = audit_sink or NullAuditSink()
        self._metrics = metric_sink or NullMetricSink()

    def record(
        self,
        *,
        action: str,
        resource_type: str,
        resource_name: str,
        outcome: str,
        reason: str,
        flow: str,
    ) -> None:
        trace_id, span_id = current_trace_ids()
        self._audit.write(
            AuditEvent(
                event_type="identity_token_transport",
                action=action,
                resource_type=resource_type,
                resource_key=hashlib.sha256(resource_name.encode()).hexdigest()[:32],
                outcome=outcome,
                reason_class=reason,
                trace_id=trace_id,
                span_id=span_id,
                attributes={"flow": flow},
            )
        )
        self._metrics.emit(
            "TokenTransportDecisions",
            dimensions={
                "action": action,
                "flow": flow,
                "outcome": outcome,
                "reason": reason,
            },
        )


class WorkloadIdentityManager:
    """Manage AgentCore workload identities and mint workload access tokens."""

    def __init__(
        self,
        *,
        control_client=None,
        data_client=None,
        aws_options: AwsClientOptions | None = None,
        session=None,
        audit_sink: AuditSink | None = None,
        metric_sink: MetricSink | None = None,
    ) -> None:
        options = aws_options or AwsClientOptions()
        self._control = control_client or options.client(
            "bedrock-agentcore-control", session=session
        )
        self._data = data_client or options.client("bedrock-agentcore", session=session)
        self._recorder = _TokenTransportRecorder(
            audit_sink=audit_sink,
            metric_sink=metric_sink,
        )

    def ensure_workload_identity(
        self,
        name: str,
        *,
        allowed_oauth2_return_urls: Sequence[str] = (),
        tags: Mapping[str, str] | None = None,
    ) -> str:
        """Create the workload identity if absent; return its ARN (idempotent)."""
        params: dict = {"name": name}
        if allowed_oauth2_return_urls:
            params["allowedResourceOauth2ReturnUrls"] = list(allowed_oauth2_return_urls)
        if tags:
            params["tags"] = dict(tags)
        try:
            arn = self._control.create_workload_identity(**params)["workloadIdentityArn"]
        except Exception as exc:  # noqa: BLE001 - narrow to conflict below
            if not _is_conflict(exc):
                self._recorder.record(
                    action="identity:workload:create",
                    resource_type="AgentCoreWorkloadIdentity",
                    resource_name=name,
                    outcome="DENY",
                    reason=_bounded_error_reason(exc),
                    flow="control",
                )
                raise
            arn = self._control.get_workload_identity(name=name)["workloadIdentityArn"]
            reason = "already_exists"
        else:
            reason = "created"
        self._recorder.record(
            action="identity:workload:create",
            resource_type="AgentCoreWorkloadIdentity",
            resource_name=name,
            outcome="ALLOW",
            reason=reason,
            flow="control",
        )
        return arn

    def delete_workload_identity(self, name: str) -> None:
        """Delete the workload identity (best-effort; ignores 'not found')."""
        try:
            self._control.delete_workload_identity(name=name)
        except Exception as exc:  # noqa: BLE001
            if not _is_not_found(exc):
                self._recorder.record(
                    action="identity:workload:delete",
                    resource_type="AgentCoreWorkloadIdentity",
                    resource_name=name,
                    outcome="DENY",
                    reason=_bounded_error_reason(exc),
                    flow="control",
                )
                raise
            reason = "not_found"
        else:
            reason = "deleted"
        self._recorder.record(
            action="identity:workload:delete",
            resource_type="AgentCoreWorkloadIdentity",
            resource_name=name,
            outcome="ALLOW",
            reason=reason,
            flow="control",
        )

    def workload_access_token(
        self, workload_name: str, *, user_jwt: str | None = None
    ) -> WorkloadAccessToken:
        """Mint a workload access token.

        With ``user_jwt`` the token is bound to the inbound user
        (``GetWorkloadAccessTokenForJWT``) — the delegated/OBO subject token.
        Without it, the workload's own standalone token is returned.
        """
        flow = "delegated_jwt" if user_jwt is not None else "workload"
        try:
            if user_jwt is not None:
                response = self._data.get_workload_access_token_for_jwt(
                    workloadName=workload_name, userToken=user_jwt
                )
            else:
                response = self._data.get_workload_access_token(workloadName=workload_name)
            result = WorkloadAccessToken(
                token=response["workloadAccessToken"],
                workload_name=workload_name,
                on_behalf_of_user=user_jwt is not None,
            )
        except Exception as exc:
            self._recorder.record(
                action="identity:workload-token:issue",
                resource_type="AgentCoreWorkloadIdentity",
                resource_name=workload_name,
                outcome="DENY",
                reason=_bounded_error_reason(exc),
                flow=flow,
            )
            raise
        self._recorder.record(
            action="identity:workload-token:issue",
            resource_type="AgentCoreWorkloadIdentity",
            resource_name=workload_name,
            outcome="ALLOW",
            reason="issued",
            flow=flow,
        )
        return result

    def managed_runtime_token(
        self,
        token: str,
        *,
        workload_name: str,
        on_behalf_of_user: bool | None = None,
    ) -> WorkloadAccessToken:
        """Adopt a Runtime-propagated WAT without guessing its subject.

        Callers must explicitly classify whether the managed token is bound to
        an inbound user. This prevents a workload-only token from accidentally
        entering a user OBO exchange.
        """

        if not token or not workload_name:
            raise ValueError("managed Runtime WAT and workload name are required")
        if on_behalf_of_user is None:
            raise ValueError(
                "managed Runtime WAT must be explicitly classified as user-bound or workload-only"
            )
        self._recorder.record(
            action="identity:workload-token:adopt",
            resource_type="AgentCoreWorkloadIdentity",
            resource_name=workload_name,
            outcome="ALLOW",
            reason="managed_runtime_propagated",
            flow="managed_runtime",
        )
        return WorkloadAccessToken(
            token=token,
            workload_name=workload_name,
            on_behalf_of_user=on_behalf_of_user,
        )

    def self_hosted_jwt_token(
        self,
        workload_name: str,
        *,
        user_jwt: str,
    ) -> WorkloadAccessToken:
        """Exchange a validated inbound JWT for a WAT on self-hosted compute."""

        if not user_jwt:
            raise ValueError("self-hosted JWT-to-WAT exchange requires a user JWT")
        return self.workload_access_token(workload_name, user_jwt=user_jwt)


class Oauth2CredentialProviderManager:
    """Manage scoped OAuth2 credential providers and the OBO token exchange."""

    def __init__(
        self,
        *,
        control_client=None,
        data_client=None,
        aws_options: AwsClientOptions | None = None,
        session=None,
        audit_sink: AuditSink | None = None,
        metric_sink: MetricSink | None = None,
    ) -> None:
        options = aws_options or AwsClientOptions()
        self._control = control_client or options.client(
            "bedrock-agentcore-control", session=session
        )
        self._data = data_client or options.client("bedrock-agentcore", session=session)
        self._region = options.region_name or getattr(
            getattr(self._control, "meta", None), "region_name", None
        )
        self._recorder = _TokenTransportRecorder(
            audit_sink=audit_sink,
            metric_sink=metric_sink,
        )

    def ensure_custom_provider(
        self,
        name: str,
        *,
        discovery_url: str,
        client_id: str,
        client_secret: str | None = None,
        client_authentication_method: str = "CLIENT_SECRET_BASIC",
        private_key_jwt: PrivateKeyJwtConfiguration | None = None,
        on_behalf_of_grant_type: str | None = None,
        actor_token_content: str = "NONE",
        actor_token_scopes: Sequence[str] = (),
        tags: Mapping[str, str] | None = None,
    ) -> str:
        """Create a CustomOauth2 provider from an OIDC discovery URL (idempotent).

        Suitable for any standards-compliant issuer (Cognito stands in for a
        corporate IdP in dev). Returns the credential provider ARN.
        """
        if client_authentication_method not in {
            "CLIENT_SECRET_BASIC",
            "CLIENT_SECRET_POST",
            "AWS_IAM_ID_TOKEN_JWT",
            "PRIVATE_KEY_JWT",
        }:
            raise ValueError("unsupported OAuth2 client authentication method")
        if on_behalf_of_grant_type not in {None, "TOKEN_EXCHANGE", "JWT_AUTHORIZATION_GRANT"}:
            raise ValueError("unsupported OAuth2 on-behalf-of grant type")
        if actor_token_content not in {"NONE", "M2M", "AWS_IAM_ID_TOKEN_JWT"}:
            raise ValueError("unsupported OAuth2 actor-token content")
        if client_authentication_method == "PRIVATE_KEY_JWT":
            if not isinstance(private_key_jwt, PrivateKeyJwtConfiguration):
                raise ValueError("Private Key JWT requires typed KMS signing configuration")
            if client_secret is not None:
                raise ValueError("Private Key JWT must not include a client secret")
            private_key_jwt.validate_region(self._region)
        elif private_key_jwt is not None:
            raise ValueError("KMS signing configuration requires PRIVATE_KEY_JWT authentication")
        elif not isinstance(client_secret, str) or not client_secret:
            raise ValueError("client-secret authentication requires a nonempty client secret")
        provider_config: dict = {
            "oauthDiscovery": {"discoveryUrl": discovery_url},
            "clientId": client_id,
            "clientAuthenticationMethod": client_authentication_method,
        }
        if private_key_jwt is not None:
            provider_config["privateKeyJwtConfig"] = private_key_jwt.to_aws()
        else:
            provider_config["clientSecret"] = client_secret
        if on_behalf_of_grant_type is not None:
            obo_config: dict = {"grantType": on_behalf_of_grant_type}
            if on_behalf_of_grant_type == "TOKEN_EXCHANGE":
                token_exchange: dict = {"actorTokenContent": actor_token_content}
                if actor_token_scopes:
                    token_exchange["actorTokenScopes"] = list(actor_token_scopes)
                obo_config["tokenExchangeGrantTypeConfig"] = token_exchange
            provider_config["onBehalfOfTokenExchangeConfig"] = obo_config
        params: dict = {
            "name": name,
            "credentialProviderVendor": "CustomOauth2",
            "oauth2ProviderConfigInput": {"customOauth2ProviderConfig": provider_config},
        }
        if tags:
            params["tags"] = dict(tags)
        try:
            arn = self._control.create_oauth2_credential_provider(**params)["credentialProviderArn"]
        except Exception as exc:  # noqa: BLE001
            if not _is_conflict(exc):
                self._recorder.record(
                    action="identity:oauth-provider:create",
                    resource_type="AgentCoreOauth2CredentialProvider",
                    resource_name=name,
                    outcome="DENY",
                    reason=_bounded_error_reason(exc),
                    flow="control",
                )
                raise
            existing = self._control.get_oauth2_credential_provider(name=name)
            if private_key_jwt is not None:
                actual = existing.get("oauth2ProviderConfigOutput", {}).get(
                    "customOauth2ProviderConfig", {}
                )
                actual_key = actual.get("privateKeyJwtConfig", {})
                desired_key = private_key_jwt.to_aws()
                if (
                    existing.get("credentialProviderVendor") != "CustomOauth2"
                    or actual.get("clientAuthenticationMethod") != "PRIVATE_KEY_JWT"
                    or actual.get("clientId") != client_id
                    or any(
                        actual_key.get(key) != desired_key[key]
                        for key in ("privateKeySource", "signingAlgorithm")
                    )
                    or any(
                        actual_key.get(key, {}) != desired_key.get(key, {})
                        for key in ("additionalHeaderClaims", "additionalPayloadClaims")
                    )
                    or actual.get("onBehalfOfTokenExchangeConfig")
                    != provider_config.get("onBehalfOfTokenExchangeConfig")
                ):
                    self._recorder.record(
                        action="identity:oauth-provider:create",
                        resource_type="AgentCoreOauth2CredentialProvider",
                        resource_name=name,
                        outcome="DENY",
                        reason="configuration_mismatch",
                        flow="control",
                    )
                    raise ValueError(
                        "existing OAuth2 provider differs from selected Private Key JWT configuration"
                    )
            arn = existing["credentialProviderArn"]
            reason = "already_exists"
        else:
            reason = "created"
        self._recorder.record(
            action="identity:oauth-provider:create",
            resource_type="AgentCoreOauth2CredentialProvider",
            resource_name=name,
            outcome="ALLOW",
            reason=reason,
            flow="control",
        )
        return arn

    def delete_provider(self, name: str) -> None:
        """Delete the credential provider (best-effort; ignores 'not found')."""
        try:
            self._control.delete_oauth2_credential_provider(name=name)
        except Exception as exc:  # noqa: BLE001
            if not _is_not_found(exc):
                self._recorder.record(
                    action="identity:oauth-provider:delete",
                    resource_type="AgentCoreOauth2CredentialProvider",
                    resource_name=name,
                    outcome="DENY",
                    reason=_bounded_error_reason(exc),
                    flow="control",
                )
                raise
            reason = "not_found"
        else:
            reason = "deleted"
        self._recorder.record(
            action="identity:oauth-provider:delete",
            resource_type="AgentCoreOauth2CredentialProvider",
            resource_name=name,
            outcome="ALLOW",
            reason=reason,
            flow="control",
        )

    def exchange_on_behalf_of(
        self,
        *,
        workload_identity_token: str,
        provider_name: str,
        scopes: Sequence[str],
        oauth2_flow: str = "ON_BEHALF_OF_TOKEN_EXCHANGE",
        session_uri: str | None = None,
        resource_return_url: str | None = None,
        force_authentication: bool | None = None,
        custom_parameters: Mapping[str, str] | None = None,
        resources: Sequence[str] = (),
        audiences: Sequence[str] = (),
    ) -> ResourceOauth2Token:
        """Exchange a workload token for a downstream resource token (OBO).

        ``ON_BEHALF_OF_TOKEN_EXCHANGE`` is the delegated RFC 8693/JWT-grant
        transport. ``USER_FEDERATION`` is the separate 3LO browser-consent flow
        and may return an authorization URL plus session URI instead of a token.
        """
        if oauth2_flow not in {
            "USER_FEDERATION",
            "M2M",
            "ON_BEHALF_OF_TOKEN_EXCHANGE",
        }:
            raise ValueError("unsupported AgentCore OAuth2 flow")
        if not scopes:
            raise ValueError("at least one OAuth2 scope is required")
        if oauth2_flow == "ON_BEHALF_OF_TOKEN_EXCHANGE" and not audiences:
            raise ValueError("OBO token exchange requires an exact downstream audience")
        params: dict = {
            "workloadIdentityToken": workload_identity_token,
            "resourceCredentialProviderName": provider_name,
            "scopes": list(scopes),
            "oauth2Flow": oauth2_flow,
        }
        if session_uri is not None:
            params["sessionUri"] = session_uri
        if resource_return_url is not None:
            params["resourceOauth2ReturnUrl"] = resource_return_url
        if force_authentication is not None:
            params["forceAuthentication"] = force_authentication
        if custom_parameters:
            params["customParameters"] = dict(custom_parameters)
        if resources:
            params["resources"] = list(resources)
        if audiences:
            params["audiences"] = list(audiences)
        try:
            response = self._data.get_resource_oauth2_token(**params)
            result = ResourceOauth2Token(
                access_token=response.get("accessToken"),
                session_status=response.get("sessionStatus"),
                authorization_url=response.get("authorizationUrl"),
                session_uri=response.get("sessionUri"),
            )
        except Exception as exc:
            self._recorder.record(
                action="identity:oauth-token:exchange",
                resource_type="AgentCoreOauth2CredentialProvider",
                resource_name=provider_name,
                outcome="DENY",
                reason=_bounded_error_reason(exc),
                flow=oauth2_flow.lower(),
            )
            raise
        self._recorder.record(
            action="identity:oauth-token:exchange",
            resource_type="AgentCoreOauth2CredentialProvider",
            resource_name=provider_name,
            outcome="ALLOW",
            reason="issued" if result.access_token else "authorization_pending",
            flow=oauth2_flow.lower(),
        )
        return result

    def exchange_user_on_behalf_of(
        self,
        *,
        workload_access_token: WorkloadAccessToken,
        provider_name: str,
        scopes: Sequence[str],
        audience: str,
        resource: str | None = None,
    ) -> ResourceOauth2Token:
        """Perform the safe high-level user OBO exchange.

        The subject must be a JWT-bound AgentCore workload token produced by
        ``GetWorkloadAccessTokenForJWT`` or explicitly classified managed
        Runtime propagation. One exact audience and a minimal unique scope set
        are required; raw subject-token parameters cannot be overridden.
        """

        if not workload_access_token.on_behalf_of_user:
            raise ValueError("user OBO requires a JWT-bound workload access token")
        normalized_scopes = tuple(scope.strip() for scope in scopes)
        if not normalized_scopes or any(not scope for scope in normalized_scopes):
            raise ValueError("user OBO requires non-empty downstream scopes")
        if len(set(normalized_scopes)) != len(normalized_scopes):
            raise ValueError("user OBO scopes must be unique")
        exact_audience = audience.strip()
        if not exact_audience:
            raise ValueError("user OBO requires one exact downstream audience")
        resources = (resource.strip(),) if resource and resource.strip() else ()
        return self.exchange_on_behalf_of(
            workload_identity_token=workload_access_token.token,
            provider_name=provider_name,
            scopes=normalized_scopes,
            resources=resources,
            audiences=(exact_audience,),
        )


_BEARER_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]+$")


class TokenVaultGatewaySigner:
    """Authorize a Runtime agent's calls to a CUSTOM_JWT Gateway with a Token Vault access token (Bearer).

    A JWT Gateway refuses SigV4, and Cognito has no on-behalf-of token exchange, so the agent presents its own
    machine client's ``client_credentials`` token: per request, the current invocation's workload access token
    (``workload_token``, the one AgentCore Runtime hands the agent) is exchanged with ``GetResourceOauth2Token``
    (``oauth2Flow`` M2M) at the named credential provider for the Gateway scopes. The client secret never leaves the
    Token Vault; the token is never stored. The user identity and policy session ride in the platform-managed
    workload access token on the outbound hop, which this signer neither reads nor sets. Drop-in for the Gateway
    clients' ``signer`` seam (``RequestSigner``).
    """

    def __init__(
        self,
        provider_name: str,
        scopes: Sequence[str],
        workload_token: Callable[[], str | None],
        *,
        manager: Oauth2CredentialProviderManager,
    ) -> None:
        if not provider_name or not scopes or any(not scope for scope in scopes):
            raise ValueError("a credential provider name and at least one Gateway scope are required")
        self._provider = provider_name
        self._scopes = tuple(scopes)
        self._workload_token = workload_token
        self._manager = manager

    @classmethod
    def from_environ(
        cls,
        environ: Mapping[str, str],
        workload_token: Callable[[], str | None],
        *,
        manager: Oauth2CredentialProviderManager | None = None,
    ) -> TokenVaultGatewaySigner:
        """The references AIGP's use-case template sets on the Runtime (a missing one fails closed, KeyError)."""

        return cls(
            environ["AIGP_GATEWAY_CREDENTIAL_PROVIDER"],
            (environ["AIGP_GATEWAY_SCOPE"],),
            workload_token,
            manager=manager or Oauth2CredentialProviderManager(),
        )

    def __call__(
        self,
        *,
        method: str,
        url: str,
        body: bytes,
        service: str,
        region: str,
        headers: Mapping[str, str] | None = None,
        session=None,
    ) -> dict[str, str]:
        if urlparse(url).scheme.lower() != "https":
            raise AuthenticationError("bearer tokens are sent over HTTPS only")
        workload_token = self._workload_token()
        if not workload_token:
            raise AuthenticationError("this invocation carries no workload access token for the Token Vault")
        # shortcut: one GetResourceOauth2Token per Gateway request; cache by expiry if its latency shows up.
        token = self._manager.exchange_on_behalf_of(
            workload_identity_token=workload_token,
            provider_name=self._provider,
            scopes=self._scopes,
            oauth2_flow="M2M",
        ).access_token
        if not token or not _BEARER_TOKEN.fullmatch(token):
            raise AuthenticationError("the Token Vault returned no usable Gateway access token")
        signed = {
            key: value
            for key, value in (headers or {}).items()
            if value is not None and key.lower() != "authorization"
        }
        signed["Authorization"] = f"Bearer {token}"
        return signed


class OutboundWebIdentityFederation:
    """GA IAM/STS outbound federation with readiness and audience controls."""

    def __init__(
        self,
        *,
        allowed_audiences: Sequence[str],
        iam_client=None,
        sts_client=None,
        aws_options: AwsClientOptions | None = None,
        session=None,
    ) -> None:
        if not allowed_audiences:
            raise ValueError("outbound federation requires an audience allowlist")
        if len(allowed_audiences) > 10:
            raise ValueError("outbound federation supports at most ten audiences")
        if len(allowed_audiences) != len(set(allowed_audiences)):
            raise ValueError("outbound federation audiences must be unique")
        if any(not value.strip() for value in allowed_audiences):
            raise ValueError("outbound federation audiences must be non-empty")
        self._allowed = frozenset(allowed_audiences)
        options = aws_options or AwsClientOptions()
        self._iam = iam_client or options.client("iam", session=session)
        self._sts = sts_client or options.client("sts", session=session)

    def readiness(self) -> tuple[bool, str | None]:
        """Return whether account-level outbound JWT vending is enabled."""

        response = self._iam.get_outbound_web_identity_federation_info()
        issuer = response.get("IssuerIdentifier")
        return bool(response.get("JwtVendingEnabled") and issuer), issuer

    def issue(
        self,
        *,
        audience: str,
        duration_seconds: int = 900,
        signing_algorithm: str = "RS256",
        tags: Mapping[str, str] | None = None,
    ) -> OutboundWebIdentityToken:
        """Issue an AWS web identity token only after readiness/audience checks."""

        if audience not in self._allowed:
            raise ValueError("outbound web identity audience is not allowlisted")
        if not 60 <= duration_seconds <= 3_600:
            raise ValueError("outbound web identity duration must be 60-3600 seconds")
        if signing_algorithm not in {"RS256", "ES384"}:
            raise ValueError("outbound web identity signing algorithm must be RS256 or ES384")
        if len(tags or {}) > 50:
            raise ValueError("outbound web identity supports at most 50 session tags")
        ready, issuer = self.readiness()
        if not ready or not issuer:
            raise RuntimeError("AWS outbound web identity federation is not ready")
        response = self._sts.get_web_identity_token(
            Audience=[audience],
            DurationSeconds=duration_seconds,
            SigningAlgorithm=signing_algorithm,
            Tags=[{"Key": key, "Value": value} for key, value in sorted((tags or {}).items())],
        )
        return OutboundWebIdentityToken(
            token=response["WebIdentityToken"],
            expiration=response["Expiration"],
            audience=audience,
            issuer_identifier=issuer,
        )


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        return str(response.get("Error", {}).get("Code", "") or "")
    return ""


def _is_conflict(exc: Exception) -> bool:
    return _error_code(exc) in {
        "ConflictException",
        "ResourceAlreadyExistsException",
    }


def _is_not_found(exc: Exception) -> bool:
    return _error_code(exc) in {"ResourceNotFoundException", "NotFoundException"}


def _bounded_error_reason(exc: Exception) -> str:
    code = _error_code(exc)
    candidate = code or type(exc).__name__
    if (
        candidate
        and len(candidate) <= 64
        and all(character.isalnum() or character in "_-" for character in candidate)
    ):
        return candidate
    return "token_transport_error"
