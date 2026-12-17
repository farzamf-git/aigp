"""Amazon Verified Permissions adapter for application/resource authorization."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any

from agentic_harness.shared.identity.authentication.models import PrincipalType
from agentic_harness.shared.identity.authorization.models import (
    AuthorizationDecision,
    AuthorizationRequest,
    DecisionEffect,
)
from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions

_DEFAULT_PRINCIPAL_TYPES = MappingProxyType(
    {
        PrincipalType.HUMAN: "Human",
        PrincipalType.SERVICE: "Service",
        PrincipalType.WORKLOAD: "Workload",
    }
)
_TRUSTED_IDENTITY_CONTEXT_KEYS = frozenset({"tenantId", "clientId", "scopes", "roles"})


@dataclass(frozen=True, slots=True)
class VerifiedPermissionsSchema:
    """Map generic identity contracts onto one Verified Permissions schema."""

    namespace: str = "AgenticIdentity"
    action_type: str = "Action"
    principal_types: Mapping[PrincipalType, str] = field(
        default_factory=lambda: _DEFAULT_PRINCIPAL_TYPES
    )
    operation_context_keys: frozenset[str] = frozenset(
        {
            "assignedReviewerKey",
            "expectedVersion",
            "prerequisiteAgeSeconds",
            "requiredApprovals",
            "resourceState",
            "resourceTenantId",
            "resourceVersion",
            "reviewState",
        }
    )

    def qualify(self, name: str) -> str:
        return f"{self.namespace}::{name}"

    def principal_type(self, principal_type: PrincipalType) -> str | None:
        value = self.principal_types.get(principal_type)
        return self.qualify(value) if value else None

    def resource_type(self, resource_type: str) -> str:
        return self.qualify(resource_type)

    @property
    def qualified_action_type(self) -> str:
        return self.qualify(self.action_type)


def _attribute_value(value: Any) -> dict:
    if isinstance(value, bool):
        return {"boolean": value}
    if isinstance(value, int):
        return {"long": value}
    if isinstance(value, datetime):
        return {"string": value.isoformat()}
    if isinstance(value, str):
        return {"string": value}
    if isinstance(value, (tuple, list, set, frozenset)):
        return {"set": [_attribute_value(item) for item in value]}
    raise TypeError(f"unsupported Verified Permissions context value: {type(value).__name__}")


class VerifiedPermissionsAuthorizer:
    """Map normalized identities to an AVP ``IsAuthorized`` request."""

    def __init__(
        self,
        policy_store_id: str,
        *,
        client=None,
        schema: VerifiedPermissionsSchema | None = None,
        aws_options: AwsClientOptions | None = None,
        session=None,
    ) -> None:
        if client is None:
            client = (aws_options or AwsClientOptions()).client(
                "verifiedpermissions",
                session=session,
            )
        self._policy_store_id = policy_store_id
        self._client = client
        self._schema = schema or VerifiedPermissionsSchema()

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        principal = request.context.principal
        if principal is not None and principal.principal_type != PrincipalType.ANONYMOUS:
            principal_type = self._schema.principal_type(principal.principal_type)
            principal_id = principal.subject_key
            tenant_id = principal.tenant_id or ""
            client_id = principal.client_id or ""
            scopes = principal.scopes
            roles = principal.roles
        elif request.context.workload is not None:
            principal_type = self._schema.principal_type(PrincipalType.WORKLOAD)
            principal_id = request.context.workload.workload_id
            tenant_id = ""
            client_id = ""
            scopes = ()
            roles = ()
        else:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="principal_missing")
        if principal_type is None:
            return AuthorizationDecision(
                effect=DecisionEffect.DENY, reason="principal_type_unsupported"
            )
        operation_context = {
            key: value
            for key, value in request.attributes.items()
            if key in self._schema.operation_context_keys
            and key not in _TRUSTED_IDENTITY_CONTEXT_KEYS
        }
        resource_context = request.resource_context
        if resource_context is not None:
            if resource_context.tenant_id is not None:
                operation_context["resourceTenantId"] = resource_context.tenant_id
            resource_state = resource_context.attributes.get("state")
            if resource_state is not None:
                operation_context["resourceState"] = resource_state
            resource_version = resource_context.attributes.get("version")
            if resource_version is not None:
                operation_context["resourceVersion"] = resource_version
            required_approvals = resource_context.attributes.get("requiredApprovals")
            if required_approvals is not None:
                operation_context["requiredApprovals"] = required_approvals
        context_values = {
            **operation_context,
            "tenantId": tenant_id,
            "clientId": client_id,
            "scopes": scopes,
            "roles": roles,
        }
        response = self._client.is_authorized(
            policyStoreId=self._policy_store_id,
            principal={"entityType": principal_type, "entityId": principal_id},
            action={
                "actionType": self._schema.qualified_action_type,
                "actionId": request.action,
            },
            resource={
                "entityType": self._schema.resource_type(request.resource_type),
                "entityId": request.resource_id,
            },
            context={
                "contextMap": {
                    key: _attribute_value(value) for key, value in context_values.items()
                }
            },
        )
        allowed = response.get("decision") == "ALLOW"
        error_codes = tuple(
            str(error.get("errorCode") or "policy_error") for error in response.get("errors", [])
        )
        policy_ids = tuple(
            item.get("policyId", "")
            for item in response.get("determiningPolicies", [])
            if item.get("policyId")
        )
        return AuthorizationDecision(
            effect=DecisionEffect.ALLOW if allowed else DecisionEffect.DENY,
            reason=(
                "verified_permissions_allow"
                if allowed
                else "verified_permissions_error"
                if error_codes
                else "verified_permissions_deny"
            ),
            determining_policies=policy_ids,
        )
