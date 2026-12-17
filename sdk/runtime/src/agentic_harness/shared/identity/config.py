"""Canonical owner-local configuration for the reusable Identity capability."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agentic_harness.shared.config.base import ConfigModel
from agentic_harness.shared.identity.actors.models import ActorBinding
from agentic_harness.shared.identity.authentication.models import IdentityProviderKind


class BaseCognitoAuthConfig(ConfigModel):
    """Optional Cognito ingress profile.

    The profile contains only non-secret relying-party and deployment intent.
    External IdP credentials remain in Secrets Manager or AgentCore Identity.
    """

    enabled: bool = False
    deployment_managed: bool = False
    user_pool_id: str | None = Field(default=None, min_length=1)
    app_client_id: str | None = Field(default=None, min_length=1)
    domain_prefix: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$",
    )
    callback_urls: list[str] = Field(default_factory=list)
    logout_urls: list[str] = Field(default_factory=list)
    resource_server_identifier: str = Field(
        default="agentic-api",
        min_length=1,
        max_length=256,
    )
    external_identity_providers: list[str] = Field(default_factory=list)
    admin_create_user_only: Literal[True] = True
    authorization_code_pkce_required: Literal[True] = True
    prevent_user_existence_errors: Literal[True] = True
    refresh_token_rotation_enabled: Literal[True] = True

    @model_validator(mode="after")
    def validate_optional_profile(self) -> BaseCognitoAuthConfig:
        if not self.enabled:
            return self
        if self.deployment_managed:
            if not self.domain_prefix or not self.callback_urls:
                raise ValueError(
                    "managed Cognito requires domain_prefix and at least one callback URL"
                )
        elif not (self.user_pool_id and self.app_client_id):
            raise ValueError(
                "consumer-managed Cognito requires user_pool_id and app_client_id"
            )
        return self


class BaseOidcAuthConfig(ConfigModel):
    """Portable OIDC/JWT ingress-boundary configuration."""

    enabled: bool = False
    provider: str = Field(
        default="generic_oidc",
        pattern="^(generic_oidc|cognito|entra_id)$",
    )
    discovery_url: str | None = None
    require_audience: bool = True
    allowed_audience: list[str] = Field(default_factory=list)
    allowed_clients: list[str] = Field(default_factory=list)
    allowed_provider_tenants: list[str] = Field(default_factory=list)
    allowed_scopes: list[str] = Field(default_factory=list)
    accepted_scopes_any: list[str] = Field(default_factory=list)
    required_scopes_all: list[str] = Field(default_factory=list)
    subject_claim: str = "sub"
    client_claim: str = "client_id"
    tenant_claim: str = "tenant_id"
    provider_tenant_claim: str | None = None
    roles_claim: str = "cognito:groups"
    principal_type_claim: str = "principal_type"
    auth_strength_claim: str = "acr"
    session_id_claim: str | None = "sid"
    token_id_claim: str = "jti"
    authentication_time_claim: str = "auth_time"
    cognito: BaseCognitoAuthConfig = Field(default_factory=BaseCognitoAuthConfig)

    @model_validator(mode="before")
    @classmethod
    def apply_provider_claim_defaults(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        provider = data.get("provider", "generic_oidc")
        if provider == "entra_id":
            data.setdefault("subject_claim", "oid")
            data.setdefault("client_claim", "azp")
            data.setdefault("provider_tenant_claim", "tid")
            data.setdefault("roles_claim", "roles")
        elif provider == "cognito":
            # Cognito access tokens bind the relying party through client_id and
            # scopes; unlike ID tokens they do not normally carry an aud claim.
            data.setdefault("require_audience", False)
            data.setdefault("client_claim", "client_id")
            data.setdefault("roles_claim", "cognito:groups")
        else:
            data.setdefault("provider_tenant_claim", data.get("tenant_claim", "tenant_id"))
        data.setdefault("provider_tenant_claim", data.get("tenant_claim", "tenant_id"))
        return data

    @model_validator(mode="after")
    def validate_scope_policy(self) -> BaseOidcAuthConfig:
        if self.allowed_scopes and self.accepted_scopes_any:
            raise ValueError("configure only one of allowed_scopes or accepted_scopes_any")
        return self


class BaseWorkloadAuthConfig(ConfigModel):
    """Private workload authentication without an external user IdP."""

    enabled: bool = False
    allowed_workload_ids: list[str] = Field(default_factory=list)
    security_domain_id: str | None = Field(default=None, min_length=1, max_length=128)


class BaseAuthConfig(ConfigModel):
    """Portable API authentication configuration owned by Identity."""

    enabled: bool = False
    mode: str = Field(default="api_key", pattern="^(api_key|oidc|workload|none)$")
    secret_id: str | None = None
    credential_provider: str | None = None
    api_key: str | None = None
    api_key_tenant_id: str | None = Field(default=None, min_length=1, max_length=128)
    jwt: BaseOidcAuthConfig = Field(default_factory=BaseOidcAuthConfig)
    workload: BaseWorkloadAuthConfig = Field(default_factory=BaseWorkloadAuthConfig)

    @model_validator(mode="after")
    def validate_authentication_mode(self) -> BaseAuthConfig:
        if not self.enabled:
            return self
        if self.mode == "none":
            raise ValueError("auth.mode cannot be none while authentication is enabled")
        if self.mode == "oidc" and not self.jwt.enabled:
            raise ValueError("auth.jwt.enabled must be true when auth.mode is oidc")
        if self.mode == "oidc" and self.jwt.provider == "cognito":
            if self.jwt.require_audience:
                raise ValueError(
                    "Cognito OIDC mode must validate access tokens through allowed_clients"
                )
            if not self.jwt.allowed_clients:
                raise ValueError("Cognito OIDC mode requires allowed_clients")
        if self.mode == "workload":
            if not self.workload.enabled:
                raise ValueError("auth.workload.enabled must be true when auth.mode is workload")
            if not self.workload.allowed_workload_ids:
                raise ValueError(
                    "auth.workload.allowed_workload_ids must be configured "
                    "when auth.mode is workload"
                )
            if not self.workload.security_domain_id:
                raise ValueError(
                    "auth.workload.security_domain_id must be configured when auth.mode is workload"
                )
        return self


class EnforcementMode(StrEnum):
    """How an authorization decision affects the caller."""

    DISABLED = "disabled"
    LOG_ONLY = "log_only"
    ENFORCE = "enforce"


class IdentityConfig(BaseModel):
    """Runtime-neutral identity configuration.

    Resource names and IDs are configuration; credentials and token material are
    deliberately not represented by this model.
    """

    model_config = ConfigDict(extra="forbid")

    mode: EnforcementMode = EnforcementMode.LOG_ONLY
    service_name: str = "agentic-application"
    environment: str = "dev"
    agent_id: str | None = None
    workload_id: str | None = None
    authorized_workloads: tuple[str, ...] = ()
    actor_bindings: tuple[ActorBinding, ...] = ()
    provider_tenant_mappings: dict[str, str] = Field(default_factory=dict)
    authority_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    authority_table: str | None = None
    avp_policy_store_id: str | None = None
    audit_firehose_name: str | None = None
    audit_outbox_table: str | None = None
    audit_required: bool = True
    require_job_authority: bool = True
    require_authority_version: bool = True
    bind_initiating_principal: bool = True
    bind_tenant: bool = True
    propagate_policy_session: bool = True

    @model_validator(mode="after")
    def validate_enforcement_dependencies(self) -> IdentityConfig:
        """Reject a silently permissive production-style configuration."""
        if self.mode == EnforcementMode.DISABLED:
            raise ValueError(
                "identity cannot be disabled; use log_only for local rollout or enforce"
            )
        if self.mode == EnforcementMode.ENFORCE:
            if any(binding.compatibility_binding for binding in self.actor_bindings):
                raise ValueError("enforce mode requires exact actor_bindings")
            if self.require_job_authority and not self.authority_table:
                raise ValueError("identity.authority_table is required in enforce mode")
            if not self.avp_policy_store_id:
                raise ValueError("identity.avp_policy_store_id is required in enforce mode")
            if self.audit_required and not (self.audit_outbox_table or self.audit_firehose_name):
                raise ValueError(
                    "identity audit_outbox_table or audit_firehose_name is required in enforce mode"
                )
        return self


class OidcConfig(BaseModel):
    """Issuer metadata consumed by a host-provided OIDC verifier."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    provider_kind: IdentityProviderKind = IdentityProviderKind.GENERIC_OIDC
    discovery_url: str | None = None
    allowed_audiences: tuple[str, ...] = ()
    allowed_clients: tuple[str, ...] = ()
    allowed_algorithms: tuple[str, ...] = ("RS256", "ES256")
    allowed_scopes: tuple[str, ...] = ()
    accepted_scopes_any: tuple[str, ...] = ()
    required_scopes_all: tuple[str, ...] = ()
    subject_claim: str | None = None
    tenant_claim: str | None = None
    roles_claim: str | None = None
    principal_type_claim: str = "principal_type"
    auth_strength_claim: str | None = None
    session_id_claim: str | None = None
    authentication_event_claim: str | None = None
    required_claims: dict[str, str | tuple[str, ...]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_scope_configuration(self) -> OidcConfig:
        if self.allowed_scopes and self.accepted_scopes_any:
            raise ValueError("use allowed_scopes or accepted_scopes_any, not both")
        if not self.allowed_algorithms:
            raise ValueError("at least one allowed OIDC signing algorithm is required")
        return self


__all__ = [
    "BaseAuthConfig",
    "BaseCognitoAuthConfig",
    "BaseOidcAuthConfig",
    "BaseWorkloadAuthConfig",
    "EnforcementMode",
    "IdentityConfig",
    "OidcConfig",
]
