"""Enterprise governance and retention routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from aigp_console_api import (
    enterprise,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.enterprise_contracts import (
    EnterpriseGovernance,
    GovernanceUpdate,
    RetentionPreview,
    RetentionRequest,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


def enterprise_router(state, access) -> APIRouter:
    allocated_application_binding = access.allocated_application_binding
    authorize_scope = access.authorize_scope
    read_action = access.read_action
    authorized_applications = access.authorized_applications
    router = APIRouter()

    @router.get("/v1/enterprise/governance", response_model=EnterpriseGovernance)
    def enterprise_governance(principal: Principal, application_ref: str | None = Query(default=None)):
        action = read_action(principal, "governance:read", "control:read")
        applications = authorized_applications(principal, action)
        selected = application_ref or next(iter(sorted(applications)), None)
        if selected is None:
            raise HTTPException(403, "An authorized application is required.")
        binding_cache = {}
        authorize_scope(principal, action, selected, binding_cache=binding_cache)
        scope = state.scopes.get(selected)
        if ((scope is not None and scope.scope_type != "application")
                or (scope is None and allocated_application_binding(
                    principal, action, selected, binding_cache) is None)):
            raise HTTPException(422, "Select a registered application scope.")
        return enterprise.governance(state, selected)

    @router.put("/v1/enterprise/governance", response_model=EnterpriseGovernance)
    def update_enterprise_governance(request: GovernanceUpdate, principal: Principal):
        authorize_scope(principal, "governance:manage", request.application_ref)
        scope = state.scopes.get(request.application_ref)
        if scope is None or scope.scope_type != "application":
            raise HTTPException(422, "Select a registered application scope.")
        return enterprise.save_governance(state, request, principal.identity.subject_key)

    @router.get("/v1/enterprise/retention", response_model=RetentionPreview)
    def retention_preview(principal: Principal):
        principal.require("retention:manage")
        applications = authorized_applications(principal, "retention:manage")
        return enterprise.retention_preview(state, applications)

    @router.post("/v1/enterprise/retention", response_model=RetentionPreview)
    def apply_retention(request: RetentionRequest, principal: Principal):
        principal.require("retention:manage")
        applications = authorized_applications(principal, "retention:manage")
        return enterprise.apply_retention(state, request.preview_digest,
                                          principal.identity.subject_key, applications)

    return router
