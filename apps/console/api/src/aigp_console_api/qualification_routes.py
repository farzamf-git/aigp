"""Release qualification routes (plan WP CTL-4): submit, evidence approval, candidate approval, stages.

T7.9: submit takes Build's evidence and records each required item's colour; evidence/approve is Accept and
reject on pending evidence is Send back (the release stays open with the reason)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.build_review import ObjectReader, catalog_from_head
from aigp_console_api.build_review_routes import (
    HelperAgentRequest,
    Proposal,
    reader_from_environment,
    run_helper_agent,
)
from aigp_console_api.qualification import (
    NativeReleaseRegistry,
    QualificationService,
    RecordsDecision,
    RecordsDecisionView,
    ReleaseRecord,
    ReleaseSubmission,
    StageRecordsApproval,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


# A decision on a release at the version it was read at.
class ReleaseDecision(ImmutableSchema):
    expected_version: int = Field(ge=0)


# Reject a release, with a reason.
class ReleaseRejection(ReleaseDecision):
    reason: str = Field(min_length=1, max_length=1024)


# Move a release to a later stage, with a reason.
class ReleaseStageChange(ReleaseRejection):
    stage: Literal["deployed", "deprecated", "retired"]


def qualification_router(state, authorize_scope, registry: NativeReleaseRegistry | None,
                         reader: ObjectReader | None = None) -> APIRouter:
    """Routes that submit, approve, reject and move releases."""
    router = APIRouter(tags=["Release qualification"])
    reader = reader if reader is not None else reader_from_environment()

    def catalog(scope_ref: str):
        """The scope's verified hub catalog (its required evidence, T7.9); fail closed when it cannot be read."""
        head = state.control_bundle_heads.get(scope_ref)
        if head is None or getattr(head, "catalog", None) is None:
            return None
        if reader is None:
            raise HTTPException(503, "The Control catalog's required evidence cannot be read here.")
        try:
            return catalog_from_head(head, reader)
        except ValueError as error:
            raise HTTPException(409, f"The Control catalog for {scope_ref} failed verification: {error}") from None

    service = QualificationService(state, registry=registry, catalog=catalog)

    def release(release_ref: str) -> ReleaseRecord:
        record = state.release_records.get(release_ref)
        if record is None:
            raise HTTPException(404, "Release not found.")
        return record

    def actor(principal: ConsolePrincipal) -> str:
        return principal.identity.subject_key

    # T7.10: the release helper agents; each proposes for a person and never approves, deploys or promotes.
    @router.post("/v1/control/releases/evidence-review", response_model=Proposal)
    def evidence_review(request: HelperAgentRequest, principal: Principal) -> Proposal:
        return run_helper_agent("evidence_review", request, principal, state=state, authorize_scope=authorize_scope)

    @router.post("/v1/control/releases/deployment-plan", response_model=Proposal)
    def deployment_planning(request: HelperAgentRequest, principal: Principal) -> Proposal:
        return run_helper_agent("deployment_planning", request, principal, state=state,
                                authorize_scope=authorize_scope)

    @router.post("/v1/control/releases", response_model=ReleaseRecord, status_code=201)
    def submit(request: ReleaseSubmission, principal: Principal) -> ReleaseRecord:
        principal.require("build:nominate")
        candidate = state.candidates.get(request.candidate_ref)
        system = candidate and (state.candidate_systems.get(candidate.candidate_ref)
                                or state.systems.get(candidate.system_ref))
        if system is None:
            raise HTTPException(404, "Candidate not found.")
        authorize_scope(principal, "build:nominate", system.application_ref)
        return service.submit(request, actor(principal))

    @router.get("/v1/control/releases", response_model=list[ReleaseRecord])
    def releases(principal: Principal, scope_ref: str = Query(..., min_length=1, max_length=512)):
        authorize_scope(principal, "control:read", scope_ref)
        return sorted((item for item in state.release_records.values() if item.control_scope_ref == scope_ref),
                      key=lambda item: item.updated_at, reverse=True)

    def controlled(release_ref: str, principal: ConsolePrincipal) -> None:
        record = release(release_ref)
        authorize_scope(principal, "control:activate", record.control_scope_ref)

    @router.post("/v1/control/releases/{release_ref}/evidence/approve", response_model=ReleaseRecord)
    def approve_evidence(release_ref: str, request: ReleaseDecision, principal: Principal) -> ReleaseRecord:
        controlled(release_ref, principal)
        return service.approve_evidence(release_ref, request.expected_version, actor(principal))

    @router.post("/v1/control/releases/{release_ref}/approve", response_model=ReleaseRecord)
    def approve(release_ref: str, request: ReleaseDecision, principal: Principal) -> ReleaseRecord:
        controlled(release_ref, principal)
        return service.approve(release_ref, request.expected_version, actor(principal))

    @router.post("/v1/control/releases/{release_ref}/stages/{stage}/approve", response_model=ReleaseRecord)
    def approve_stage(release_ref: str, stage: Annotated[str, Path(min_length=1, max_length=64)],
                      request: StageRecordsApproval, principal: Principal) -> ReleaseRecord:
        """The Control approver approves a promoted stage's records in that stage's registry (aigp promote)."""
        controlled(release_ref, principal)
        return service.approve_stage(release_ref, stage, request, actor(principal))

    @router.post("/v1/control/registry/records/{decision}", response_model=RecordsDecisionView)
    def decide_records(decision: Literal["approve", "reject"], request: RecordsDecision,
                       principal: Principal) -> RecordsDecisionView:
        """The Control approver decides on Build-submitted registry records directly (np has no certified
        candidate to release); the same registry checks as release approval."""
        authorize_scope(principal, "control:activate", request.control_scope_ref)
        return service.decide_records(request, actor(principal), approve=decision == "approve")

    @router.post("/v1/control/releases/{release_ref}/reject", response_model=ReleaseRecord)
    def reject(release_ref: str, request: ReleaseRejection, principal: Principal) -> ReleaseRecord:
        controlled(release_ref, principal)
        return service.reject(release_ref, request.expected_version, actor(principal), request.reason)

    @router.post("/v1/control/releases/{release_ref}/stage", response_model=ReleaseRecord)
    def move(release_ref: str, request: ReleaseStageChange, principal: Principal) -> ReleaseRecord:
        record = release(release_ref)
        if request.stage == "deployed":  # Execute reports the deployment of an approved release
            authorize_scope(principal, "execute:promote", record.application_ref)
        else:
            authorize_scope(principal, "control:activate", record.control_scope_ref)
        return service.move(release_ref, request.expected_version, actor(principal), request.stage, request.reason)

    return router


__all__ = ["qualification_router"]
