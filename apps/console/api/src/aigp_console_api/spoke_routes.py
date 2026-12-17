"""Spoke routes: the Controller creates, publishes and deletes spokes (CTL-2)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.control_bundles import ControlBundleHead
from aigp_console_api.spokes import (
    EffectiveControls,
    PublishSpokeBundle,
    SpokeRecord,
    SpokeRequest,
    SpokeService,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


def spoke_router(service: SpokeService, authorize_scope) -> APIRouter:
    # Full paths, no prefix: route audits read included routes as written.
    router = APIRouter(tags=["Spokes"])

    @router.post("/v1/spokes", response_model=SpokeRecord, status_code=201)
    def create_spoke(request: SpokeRequest, principal: Principal) -> SpokeRecord:
        authorize_scope(principal, "control:activate", request.hub_scope_ref)
        return service.create(request, actor_ref=principal.identity.subject_key)

    @router.get("/v1/spokes/{spoke_id}", response_model=SpokeRecord)
    def read_spoke(spoke_id: str, principal: Principal) -> SpokeRecord:
        record = service.get(spoke_id)
        authorize_scope(principal, "control:read", record.scope_ref)
        return record

    @router.get("/v1/spokes/{spoke_id}/effective", response_model=EffectiveControls)
    def effective_spoke(spoke_id: str, principal: Principal) -> EffectiveControls:
        authorize_scope(principal, "control:read", service.get(spoke_id).scope_ref)
        return service.effective(spoke_id)

    @router.post("/v1/spokes/{spoke_id}/bundle", response_model=ControlBundleHead)
    def publish_spoke(spoke_id: str, request: PublishSpokeBundle, principal: Principal) -> ControlBundleHead:
        authorize_scope(principal, "control:activate", service.get(spoke_id).scope_ref)
        return service.publish(spoke_id, request, principal.identity.subject_key)

    @router.delete("/v1/spokes/{spoke_id}", response_model=SpokeRecord)
    def delete_spoke(spoke_id: str, principal: Principal) -> SpokeRecord:
        authorize_scope(principal, "control:activate", service.get(spoke_id).hub_scope_ref)
        return service.delete(spoke_id)

    return router


__all__ = ["spoke_router"]
