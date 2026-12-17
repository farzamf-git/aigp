"""Console projections of configuration contracts owned by AIGP capabilities."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference


class ControlConfigurationField(ImmutableSchema):
    name: str
    label: str
    required: bool
    type: str
    description: str
    enum_values: tuple[str, ...] = ()
    default_value: Any = None


class ControlConfigurationRecord(ImmutableSchema):
    application_ref: Reference
    capability: str
    version: int = Field(ge=1)
    configuration: dict[str, Any]
    digest: str
    updated_at: datetime
    updated_by_ref: Reference


class ControlConfigurationUpdate(ImmutableSchema):
    expected_version: int = Field(ge=0)
    expected_governance_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    configuration: dict[str, Any]


class ControlConfigurationEntry(ImmutableSchema):
    capability: str
    label: str
    profile_refs: tuple[Reference, ...] = ()
    source_path: str
    schema_name: str
    configuration_schema: dict[str, Any]
    fields: tuple[ControlConfigurationField, ...]
    configuration: dict[str, Any] | None = None
    version: int = 0
    digest: str | None = None
    status: Literal["configured", "binding-only", "not-configured"]
    apply_status: Literal["recorded-for-certification", "not-applied"]
    inherited: Literal[True] = True
    required: bool


class IdentityDirectoryUser(ImmutableSchema):
    user_ref: Reference
    enabled: bool
    status: str


class IdentityDirectoryGroup(ImmutableSchema):
    group_ref: Reference
    actions: tuple[str, ...]
    scope_refs: tuple[str, ...]
    users: tuple[IdentityDirectoryUser, ...] = ()
    membership_complete: bool = False


class IdentityConfiguration(ImmutableSchema):
    provider_kind: str
    issuer: str | None = None
    client_ids: tuple[str, ...] = ()
    required_oauth_scope: str | None = None
    scope_claim: str
    security_domain_ref: str | None = None
    groups: tuple[IdentityDirectoryGroup, ...] = ()
    pool_configuration: dict[str, Any] = Field(default_factory=dict)
    client_configurations: tuple[dict[str, Any], ...] = ()
    identity_providers: tuple[dict[str, Any], ...] = ()
    directory_status: Literal["available", "unavailable", "not-configured"]
    directory_reason: str
    source: str
    observed_at: datetime | None = None
    management_status: Literal["external-identity-administrator"] = "external-identity-administrator"


class ControlConfigurationProjection(ImmutableSchema):
    application_ref: Reference
    governance_digest: str
    configuration_digest: str | None = None
    entries: tuple[ControlConfigurationEntry, ...]
    identity: IdentityConfiguration
