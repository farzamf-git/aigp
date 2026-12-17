"""Reference-only outbound credential definitions for Gateway targets."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class TargetAuthentication(StrEnum):
    """AgentCore outbound authentication mode without credential material."""

    GATEWAY_IAM_ROLE = "gateway_iam_role"
    CALLER_IAM_CREDENTIALS = "caller_iam_credentials"
    JWT_PASSTHROUGH = "jwt_passthrough"
    OAUTH = "oauth"
    API_KEY = "api_key"


class OAuthFlow(StrEnum):
    """Delegation semantics for an AgentCore credential provider."""

    M2M = "m2m"
    OBO = "obo"
    USER_FEDERATION = "user_federation"


class TargetCredentialPolicy(ImmutableSchema):
    """References used by AgentCore to obtain outbound target credentials."""

    authentication: TargetAuthentication = TargetAuthentication.GATEWAY_IAM_ROLE
    credential_provider_ref: str | None = Field(default=None, min_length=1, max_length=512)
    signing_service: str | None = Field(default=None, min_length=1, max_length=128)
    signing_region: str | None = Field(default=None, min_length=1, max_length=64)
    scopes: tuple[str, ...] = ()
    oauth_flow: OAuthFlow | None = None
    audience: str | None = Field(default=None, min_length=1, max_length=512)
    allowed_workload_arns: tuple[str, ...] = ()
    consent_required: bool = False

    @model_validator(mode="after")
    def _validate_provider_reference(self) -> TargetCredentialPolicy:
        provider_modes = {TargetAuthentication.OAUTH, TargetAuthentication.API_KEY}
        if self.authentication in provider_modes and self.credential_provider_ref is None:
            raise ValueError(f"{self.authentication.value} targets require credential_provider_ref")
        if self.authentication not in provider_modes and self.credential_provider_ref is not None:
            raise ValueError(
                f"{self.authentication.value} targets must not carry a credential provider ref"
            )
        if (
            (self.signing_service is not None or self.signing_region is not None)
            and self.authentication is not TargetAuthentication.GATEWAY_IAM_ROLE
        ):
            raise ValueError(
                "signing_service and signing_region are valid only with gateway_iam_role"
            )
        if self.signing_region is not None and self.signing_service is None:
            raise ValueError("signing_region requires signing_service")
        if self.authentication is TargetAuthentication.OAUTH and not self.scopes:
            raise ValueError("oauth targets require at least one scope")
        if self.authentication is not TargetAuthentication.OAUTH and self.scopes:
            raise ValueError("scopes are valid only with oauth")
        if self.authentication is TargetAuthentication.OAUTH:
            if self.oauth_flow is None:
                raise ValueError("oauth targets require an explicit oauth_flow")
            if self.audience is None:
                raise ValueError("oauth targets require an audience")
            if not self.allowed_workload_arns:
                raise ValueError("oauth targets require allowed_workload_arns")
            if self.oauth_flow is OAuthFlow.USER_FEDERATION and not self.consent_required:
                raise ValueError("user_federation targets require consent")
            if self.oauth_flow is OAuthFlow.M2M and self.consent_required:
                raise ValueError("m2m targets must not require user consent")
        elif (
            self.oauth_flow is not None
            or self.audience is not None
            or self.allowed_workload_arns
            or self.consent_required
        ):
            raise ValueError("OAuth delegation fields are valid only with oauth")
        return self


__all__ = ["OAuthFlow", "TargetAuthentication", "TargetCredentialPolicy"]
