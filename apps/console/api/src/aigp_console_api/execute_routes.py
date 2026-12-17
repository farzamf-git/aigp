"""Execute nominations, fleet, releases, deployment reviews, candidates and promotions routes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import AwareDatetime, Field

from agentic_harness.control_plane.routing import AvailabilityAction, TargetAvailabilityOverride
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api import (
    enterprise,
)
from aigp_console_api.auth import ConsolePrincipal, development_auth, resolve_principal
from aigp_console_api.contracts import (
    ConsoleDeploymentTarget,
    DeploymentReviewProjection,
    EvidenceProjection,
    HealthProjection,
    OperationalSummary,
    PromotionProjection,
    PublishedSDKRelease,
    Reference,
    ReleaseCandidate,
    ReviewProjection,
)
from aigp_console_api.enterprise_contracts import (
    CandidateNomination,
    FleetDeployment,
)
from aigp_console_api.operations_contracts import (
    RetireNominationRequest,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


class PromotionRequest(ImmutableSchema):
    candidate_ref: Reference
    environment: Reference


class PrepareReviewRequest(ImmutableSchema):
    candidate_ref: Reference
    target_ref: Reference


class ReviewDecisionRequest(ImmutableSchema):
    expected_plan_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class OverrideRequest(ImmutableSchema):
    target_ref: Reference
    routing_scope: Reference
    action: AvailabilityAction
    reason_code: str = Field(min_length=1, max_length=128, pattern=r"\S")
    expires_at: AwareDatetime
    expected_version: int | None = Field(default=None, ge=1)


def execute_router(state, access, reads, execute, reviewed, overrides) -> tuple[APIRouter, SimpleNamespace]:
    authorize_scope = access.authorize_scope
    permitted_scope = access.permitted_scope
    authorize_job = access.authorize_job
    authorize_review = access.authorize_review
    read_action = access.read_action
    fleet_projection = reads.fleet_projection
    router = APIRouter()

    @router.get("/v1/execute/nominations", response_model=list[CandidateNomination])
    def execute_nominations(principal: Principal):
        principal.require("execute:read")
        return sorted([item for item in state.nominations.values()
                       if permitted_scope(principal, "execute:read", item.application_ref)
                       and permitted_scope(principal, "execute:read", item.environment)],
                      key=lambda item: item.nominated_at, reverse=True)

    @router.get("/v1/execute/fleet", response_model=list[FleetDeployment])
    def fleet_inventory(principal: Principal):
        return fleet_projection(principal)

    @router.get("/v1/releases/agents", response_model=list[FleetDeployment])
    def agent_releases(principal: Principal):
        read_action(principal, "releases:read", "build:read", "fleet:read", "execute:read")
        items = enterprise.fleet(state, include_history=True)
        permitted = {
            pair: any(permitted_scope(principal, action, pair[0]) and permitted_scope(principal, action, pair[1])
                      for action in ("releases:read", "build:read", "fleet:read", "execute:read"))
            for pair in {(item.application_ref, item.environment) for item in items}
        }
        return [item for item in items if permitted[(item.application_ref, item.environment)]]

    @router.post("/v1/execute/nominations/{nomination_ref}/retire", response_model=CandidateNomination)
    def retire_nomination(nomination_ref: str, request: RetireNominationRequest, principal: Principal,
                          idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None):
        principal.require("execute:retire")
        item = state.nominations.get(nomination_ref)
        if item is None:
            raise HTTPException(404, "Nomination not found.")
        authorize_scope(principal, "execute:retire", item.application_ref)
        authorize_scope(principal, "execute:retire", item.environment)
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key is required.")
        return enterprise.retire_nomination(state, item, request, principal.identity.subject_key, idempotency_key)

    @router.get("/v1/releases", response_model=list[PublishedSDKRelease])
    def published_releases(principal: Principal):
        action = read_action(principal, "releases:read", "build:read")
        if not any(permitted_scope(principal, action, scope.safe_ref) for scope in state.scopes.values()):
            raise HTTPException(403, "An authorized adopter scope is required.")
        document = state.worker_documents.get("published-release")
        return [document.attributes] if document else []

    @router.get("/v1/execute/targets", response_model=list[ConsoleDeploymentTarget])
    def deployment_targets(principal: Principal):
        principal.require("execute:read")
        return [target for target in state.targets.values()
                if permitted_scope(principal, "execute:read", target.environment)
                and permitted_scope(principal, "execute:read", target.application_ref)]

    @router.get("/v1/execute/deployment-reviews", response_model=list[DeploymentReviewProjection])
    def list_deployment_reviews(principal: Principal):
        principal.require("execute:read")
        result = []
        for item in state.deployment_reviews.values():
            if item.review_ref in state.archives:
                continue
            try:
                authorize_review(principal, "execute:read", item.review_ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
            else:
                result.append(item)
        return sorted(result, key=lambda item: item.created_at)

    @router.post("/v1/execute/deployment-reviews", response_model=DeploymentReviewProjection, status_code=202)
    def prepare_review(request: PrepareReviewRequest, principal: Principal,
                       idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None):
        principal.require("execute:prepare")
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key is required.")
        target = state.targets.get(request.target_ref)
        if target is None:
            raise HTTPException(404, "Deployment target not found.")
        authorize_scope(principal, "execute:prepare", target.environment)
        authorize_scope(principal, "execute:prepare", target.application_ref)
        return reviewed.prepare(request.candidate_ref, request.target_ref, principal.identity.subject_key, idempotency_key)

    @router.post("/v1/execute/deployment-reviews/{review_ref}/approval", response_model=DeploymentReviewProjection)
    def approve_review(review_ref: str, request: ReviewDecisionRequest, principal: Principal, http_request: Request):
        item = authorize_review(principal, "execute:approve", review_ref)
        decision = principal.require("execute:approve", item.environment)
        event = http_request.scope.get("aws.event", {})
        request_ref = event.get("requestContext", {}).get("requestId", "development-request")
        return reviewed.approve(review_ref, request.expected_plan_digest, principal.identity.subject_key, decision, request_ref)

    @router.post("/v1/execute/deployment-reviews/{review_ref}/execute", response_model=DeploymentReviewProjection, status_code=202)
    def execute_review(review_ref: str, request: ReviewDecisionRequest, principal: Principal,
                       idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None):
        principal.require("execute:promote")
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key is required.")
        authorize_review(principal, "execute:promote", review_ref)
        return reviewed.execute(review_ref, request.expected_plan_digest, principal.identity.subject_key, idempotency_key)

    @router.get("/v1/execute/candidates", response_model=list[ReleaseCandidate])
    def list_executable_candidates(principal: Principal, application_ref: str | None = Query(default=None)) -> list[ReleaseCandidate]:
        principal.require("execute:read")
        if application_ref is not None:
            authorize_scope(principal, "execute:read", application_ref)
        return sorted([
            candidate
            for candidate in state.candidates.values()
            if candidate.state == "certified" and candidate.candidate_ref not in state.archives
            and (system := state.candidate_systems.get(candidate.candidate_ref) or state.systems.get(candidate.system_ref)) is not None
            and (application_ref is None or system.application_ref == application_ref)
            and permitted_scope(principal, "execute:read", system.application_ref)
        ], key=lambda candidate: candidate.created_at, reverse=True)

    @router.get(
        "/v1/execute/candidates/{candidate_ref:path}",
        response_model=ReleaseCandidate,
    )
    def get_executable_candidate(
        candidate_ref: str,
        principal: Principal,
    ) -> ReleaseCandidate:
        principal.require("execute:read")
        candidate = state.candidates.get(candidate_ref)
        if candidate is None or candidate.state != "certified":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "certified candidate not found")
        system = state.candidate_systems.get(candidate.candidate_ref) or state.systems.get(candidate.system_ref)
        if system is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "candidate system is unavailable")
        authorize_scope(principal, "execute:read", system.application_ref)
        return candidate

    @router.post("/v1/execute/promotions", response_model=PromotionProjection)
    def promote(
        request: PromotionRequest,
        principal: Principal,
        idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None,
    ) -> PromotionProjection:
        if not development_auth():
            raise HTTPException(422, "Hosted execution requires preparation and scoped approval through deployment-reviews.")
        principal.require("execute:promote", request.environment)
        if not idempotency_key:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Idempotency-Key is required")
        return execute.promote(
            request.candidate_ref,
            environment=request.environment,
            requested_by_ref=principal.identity.subject_key,
            idempotency_key=idempotency_key,
        )

    @router.get("/v1/execute/promotions", response_model=list[PromotionProjection])
    def list_promotions(principal: Principal) -> list[PromotionProjection]:
        principal.require("execute:read")
        return [
            item
            for item in state.promotions.values()
            if permitted_scope(principal, "execute:read", item.environment)
        ]

    @router.get(
        "/v1/execute/promotions/{promotion_ref}",
        response_model=PromotionProjection,
    )
    def get_promotion(
        promotion_ref: str,
        principal: Principal,
    ) -> PromotionProjection:
        principal.require("execute:read")
        promotion = state.promotions.get(promotion_ref)
        if promotion is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "promotion not found")
        authorize_scope(principal, "execute:read", promotion.environment)
        return promotion

    @router.get("/v1/execute/live", response_model=OperationalSummary)
    def live(principal: Principal, scope_ref: str = Query(...)) -> OperationalSummary:
        authorize_scope(principal, "execute:read", scope_ref)
        return execute.summary(scope_ref)

    @router.get("/v1/execute/health", response_model=list[HealthProjection])
    def health(
        principal: Principal,
        scope_ref: str = Query(...),
    ) -> list[HealthProjection]:
        authorize_scope(principal, "execute:read", scope_ref)
        return [item for item in state.health.values() if item.scope_ref == scope_ref
                and (item.application_ref is None or permitted_scope(principal, "execute:read", item.application_ref))]

    @router.get("/v1/execute/reviews", response_model=list[ReviewProjection])
    def reviews(
        principal: Principal,
        scope_ref: str = Query(...),
    ) -> list[ReviewProjection]:
        authorize_scope(principal, "execute:read", scope_ref)
        return [item for item in state.reviews.values() if item.scope_ref == scope_ref]

    @router.get("/v1/execute/evidence", response_model=list[EvidenceProjection])
    def evidence(
        principal: Principal,
        journey_ref: str = Query(...),
    ) -> list[EvidenceProjection]:
        principal.require("evidence:query")
        related = [job for job in state.jobs.values() if job.journey_ref == journey_ref]
        if not related:
            raise HTTPException(404, "Evidence journey not found.")
        for job in related:
            authorize_job(principal, job)
            authorize_job(principal, job, "evidence:query")
        return [item for item in state.evidence.values() if item.journey_ref == journey_ref]

    @router.post("/v1/execute/resilience/overrides", response_model=TargetAvailabilityOverride)
    def put_override(
        request: OverrideRequest,
        principal: Principal,
        idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None,
    ):
        authorize_scope(principal, "execute:resilience", request.routing_scope)
        authorization_decision_ref = principal.require(
            "execute:resilience",
            request.routing_scope,
        )
        if not idempotency_key:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Idempotency-Key is required")
        # DR20: the one overrides write path (executor_routes.OverridesWriter); the drain path stays usable
        # without the Gateway, so the document is deployed only where a publisher is configured.
        return overrides.write(
            description=f"{request.action.value} {request.routing_scope} {request.target_ref}",
            require_gateway=False,
            target_ref=request.target_ref,
            routing_scope=request.routing_scope,
            action=request.action,
            reason_code=request.reason_code,
            expires_at=request.expires_at,
            expected_version=request.expected_version,
            requested_by_ref=principal.identity.subject_key,
            authorization_decision_ref=authorization_decision_ref,
            idempotency_key=idempotency_key,
        )

    # The assistant reads these three projections with the caller's own authority.
    return router, SimpleNamespace(execute_nominations=execute_nominations,
                                   list_deployment_reviews=list_deployment_reviews,
                                   published_releases=published_releases)
