"""AgentCore Identity integration for Gateway authorization and propagation."""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import TYPE_CHECKING

from pydantic import Field, field_validator

from agentic_harness.control_plane.gateway.errors import GatewayAuthorizationError
from agentic_harness.control_plane.gateway.transport.signing import (
    RequestSigner,
    sign_gateway_request,
)
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity import AuthorizationRequest, IdentityContext, IdentityService
from agentic_harness.shared.identity.context import current_identity
from agentic_harness.shared.identity.integrations.agentcore import outbound_agentcore_headers
from agentic_harness.shared.identity.propagation import POLICY_SESSION_HEADER

if TYPE_CHECKING:
    from agentic_harness.control_plane.gateway.targets.common import GatewayTargetDefinition


class TargetAuthorizationMode(StrEnum):
    """How application preflight composes with native AgentCore enforcement."""

    APPLICATION_PREFLIGHT_AND_AGENTCORE = "application_preflight_and_agentcore"
    AGENTCORE_NATIVE = "agentcore_native"

    # Source compatibility aliases. Old serialized values are normalized below.
    IDENTITY_SERVICE = "application_preflight_and_agentcore"
    GATEWAY_ONLY = "agentcore_native"

    @classmethod
    def _missing_(cls, value: object) -> TargetAuthorizationMode | None:
        """Accept legacy serialized values during the compatibility window."""

        return {
            "identity_service": cls.APPLICATION_PREFLIGHT_AND_AGENTCORE,
            "gateway_only": cls.AGENTCORE_NATIVE,
        }.get(value)


class TargetIdentityPolicy(ImmutableSchema):
    """Identity requirements applied before native Gateway enforcement."""

    authorization_mode: TargetAuthorizationMode = TargetAuthorizationMode.AGENTCORE_NATIVE
    action: str = Field(default="gateway:invoke", min_length=1, max_length=128)
    resource_type: str = Field(default="GatewayTarget", min_length=1, max_length=128)
    require_identity: bool = False
    require_job_authority: bool = False
    propagate_job_identity: bool = True

    @field_validator("authorization_mode", mode="before")
    @classmethod
    def _normalize_legacy_mode(cls, value: object) -> object:
        return {
            "identity_service": TargetAuthorizationMode.APPLICATION_PREFLIGHT_AND_AGENTCORE,
            "gateway_only": TargetAuthorizationMode.AGENTCORE_NATIVE,
        }.get(value, value)


IdentityProvider = Callable[[], IdentityContext | None]


def resolve_identity(
    explicit: IdentityContext | None,
    provider: IdentityProvider | None = None,
) -> IdentityContext | None:
    """Resolve an explicit identity first, then the current async-safe context."""

    if explicit is not None:
        return explicit
    return (provider or current_identity)()


def authorize_target(
    definition: GatewayTargetDefinition,
    *,
    identity_service: IdentityService | None,
    identity: IdentityContext | None,
    resource_id: str | None = None,
):
    """Authorize one exact target/action before any network request is sent."""

    policy = definition.identity
    if policy.require_identity and identity is None:
        raise GatewayAuthorizationError(f"target {definition.name!r} requires identity")
    if policy.require_job_authority and (
        identity is None or identity.job is None or identity.job.authority_id is None
    ):
        raise GatewayAuthorizationError(f"target {definition.name!r} requires job authority")
    if policy.authorization_mode is TargetAuthorizationMode.AGENTCORE_NATIVE:
        return None
    if identity_service is None:
        raise GatewayAuthorizationError(
            f"target {definition.name!r} requires an IdentityService; "
            "set authorization_mode='agentcore_native' only when native AgentCore "
            "Identity and Policy are the explicitly selected authorization boundary"
        )
    return identity_service.authorize(
        AuthorizationRequest(
            context=identity or IdentityContext(),
            action=policy.action,
            resource_type=policy.resource_type,
            resource_id=resource_id or definition.name,
        )
    )


def propagation_headers(
    definition: GatewayTargetDefinition,
    identity: IdentityContext | None,
) -> dict[str, str]:
    """Return only the identity references valid for this protocol."""

    from agentic_harness.control_plane.gateway.targets.types import TargetProtocol

    if identity is None or not definition.identity.propagate_job_identity:
        return {}
    if definition.protocol == TargetProtocol.AGENTCORE_RUNTIME:
        return outbound_agentcore_headers(identity)
    if identity.job is not None:
        return {POLICY_SESSION_HEADER: identity.job.policy_session_id}
    return {}


__all__ = [
    "IdentityProvider",
    "RequestSigner",
    "TargetAuthorizationMode",
    "TargetIdentityPolicy",
    "authorize_target",
    "propagation_headers",
    "resolve_identity",
    "sign_gateway_request",
]
