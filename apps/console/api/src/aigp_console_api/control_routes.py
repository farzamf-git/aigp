"""Control configuration, draft, profile and activation routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import Field

from agentic_harness.core import ControlProfileManifest
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api import control_configuration
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.build_review_routes import HelperAgentRequest, Proposal, run_helper_agent
from aigp_console_api.contracts import (
    ControlActivation,
    ControlDraft,
    ControlEvent,
    ControlImpact,
    ControlSimulation,
    Reference,
)
from aigp_console_api.control_configuration_contracts import (
    ControlConfigurationProjection,
    ControlConfigurationUpdate,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


# A new draft manifest with the revision it was edited on.
class DraftUpdate(ImmutableSchema):
    manifest: ControlProfileManifest
    expected_revision: int = Field(ge=1)


# Activate a draft by its digest on the head version it was edited on.
class ActivationRequest(ImmutableSchema):
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    # CON-4: the bundle head version the Controller edited on (0: none yet); a moved head is refused with 409.
    expected_head_version: int | None = Field(default=None, ge=0)


# Roll a scope back to an earlier profile.
class RollbackRequest(ImmutableSchema):
    scope_ref: Reference


def control_router(state, access, control) -> APIRouter:
    """Routes of the Control plane: drafts, simulation, impact, activation and rollback."""
    allocated_application_binding = access.allocated_application_binding
    authorize_scope = access.authorize_scope
    permitted_scope = access.permitted_scope
    read_action = access.read_action
    router = APIRouter()

    # T7.10: the Control helper agents; each proposes for the Controller and never gates, writes or enforces.
    @router.post("/v1/control/drafts/contradiction-check", response_model=Proposal)
    def contradiction_check(request: HelperAgentRequest, principal: Principal) -> Proposal:
        return run_helper_agent("contradiction_check", request, principal, state=state, authorize_scope=authorize_scope)

    @router.post("/v1/control/policy-drafting", response_model=Proposal)
    def policy_drafting(request: HelperAgentRequest, principal: Principal) -> Proposal:
        return run_helper_agent("policy_drafting", request, principal, state=state, authorize_scope=authorize_scope)

    @router.get("/v1/control/configurations", response_model=ControlConfigurationProjection)
    def control_configurations(application_ref: str, principal: Principal):
        action = read_action(principal, "control:read", "governance:read")
        binding_cache = {}
        authorize_scope(principal, action, application_ref, binding_cache=binding_cache)
        scope = state.scopes.get(application_ref)
        if ((scope is not None and scope.scope_type != "application")
                or (scope is None and allocated_application_binding(
                    principal, action, application_ref, binding_cache) is None)):
            raise HTTPException(404, "Registered application scope not found.")
        return control_configuration.projection(state, application_ref,
            directory=permitted_scope(principal, "control:read", application_ref,
                                      binding_cache=binding_cache))

    @router.put("/v1/control/configurations/{capability}", response_model=ControlConfigurationProjection)
    def update_control_configuration(capability: str, request: ControlConfigurationUpdate, application_ref: str, principal: Principal):
        authorize_scope(principal, "governance:manage", application_ref)
        scope = state.scopes.get(application_ref)
        if scope is None or scope.scope_type != "application":
            raise HTTPException(422, "Control configuration requires a registered application scope.")
        return control_configuration.save_configuration(state, application_ref, capability, request, principal.identity.subject_key)

    @router.post("/v1/control/drafts", response_model=ControlDraft, status_code=201)
    def create_control_draft(
        manifest: ControlProfileManifest,
        principal: Principal,
    ) -> ControlDraft:
        authorize_scope(principal, "control:draft", manifest.scope_ref)
        return control.create_draft(manifest)

    @router.get("/v1/control/profiles", response_model=list[ControlProfileManifest])
    def list_control_profiles(
        principal: Principal,
        scope_ref: str | None = Query(default=None),
    ) -> list[ControlProfileManifest]:
        principal.require("control:read")
        if scope_ref is not None:
            authorize_scope(principal, "control:read", scope_ref)
        return [
            item
            for item in state.profiles.values()
            if (scope_ref is None or item.scope_ref == scope_ref)
            and permitted_scope(principal, "control:read", item.scope_ref)
        ]

    @router.get("/v1/control/activation", response_model=ControlActivation | None)
    def active_control(principal: Principal, scope_ref: str) -> ControlActivation | None:
        authorize_scope(principal, "control:read", scope_ref)
        return state.activations.get(scope_ref)

    @router.get(
        "/v1/control/profiles/{profile_ref:path}",
        response_model=ControlProfileManifest,
    )
    def get_control_profile(
        profile_ref: str,
        principal: Principal,
    ) -> ControlProfileManifest:
        principal.require("control:read")
        profile = state.profiles.get(profile_ref)
        if profile is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "control profile not found")
        authorize_scope(principal, "control:read", profile.scope_ref)
        return profile

    @router.patch("/v1/control/drafts/{draft_ref}", response_model=ControlDraft)
    def update_control_draft(
        draft_ref: str,
        request: DraftUpdate,
        principal: Principal,
    ) -> ControlDraft:
        principal.require("control:draft")
        current = control.effective(draft_ref)
        authorize_scope(principal, "control:draft", current.manifest.scope_ref)
        if current.manifest.scope_ref != request.manifest.scope_ref:
            raise HTTPException(409, "A draft cannot change its owning scope.")
        return control.update_draft(
            draft_ref,
            manifest=request.manifest,
            expected_revision=request.expected_revision,
        )

    @router.get("/v1/control/drafts/{draft_ref}/effective", response_model=ControlDraft)
    def effective_control(draft_ref: str, principal: Principal) -> ControlDraft:
        principal.require("control:read")
        draft = control.effective(draft_ref)
        authorize_scope(principal, "control:read", draft.manifest.scope_ref)
        return draft

    @router.post("/v1/control/drafts/{draft_ref}/simulate", response_model=ControlSimulation)
    def simulate_control(draft_ref: str, principal: Principal) -> ControlSimulation:
        principal.require("control:simulate")
        draft = control.effective(draft_ref)
        authorize_scope(principal, "control:simulate", draft.manifest.scope_ref)
        return control.simulate(draft_ref)

    @router.post("/v1/control/drafts/{draft_ref}/impact", response_model=ControlImpact)
    def impact_control(draft_ref: str, principal: Principal) -> ControlImpact:
        principal.require("control:simulate")
        draft = control.effective(draft_ref)
        authorize_scope(principal, "control:simulate", draft.manifest.scope_ref)
        return control.impact(draft_ref)

    @router.post("/v1/control/drafts/{draft_ref}/activate", response_model=ControlActivation)
    def activate_control(
        draft_ref: str,
        request: ActivationRequest,
        principal: Principal,
    ) -> ControlActivation:
        principal.require("control:activate")
        draft = control.effective(draft_ref)
        authorization_decision_ref = authorize_scope(principal, "control:activate", draft.manifest.scope_ref)
        return control.activate(
            draft_ref,
            expected_digest=request.expected_digest,
            activated_by_ref=principal.identity.subject_key,
            authorization_decision_ref=authorization_decision_ref,
            expected_head_version=request.expected_head_version,
        )

    @router.post(
        "/v1/control/profiles/{profile_ref:path}/rollback",
        response_model=ControlActivation,
    )
    def rollback_control(
        profile_ref: str,
        request: RollbackRequest,
        principal: Principal,
    ) -> ControlActivation:
        authorization_decision_ref = authorize_scope(principal, "control:activate", request.scope_ref)
        return control.rollback(
            profile_ref,
            scope_ref=request.scope_ref,
            activated_by_ref=principal.identity.subject_key,
            authorization_decision_ref=authorization_decision_ref,
        )

    @router.get("/v1/control/events", response_model=list[ControlEvent])
    def control_events(
        principal: Principal,
        scope_ref: str = Query(...),
    ) -> list[ControlEvent]:
        authorize_scope(principal, "control:read", scope_ref)
        return [
            item
            for item in state.control_events.values()
            if item.scope_ref == scope_ref
        ]

    return router
