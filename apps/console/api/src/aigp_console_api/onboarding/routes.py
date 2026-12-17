"""Authenticated onboarding HTTP surface; commands share one lifecycle service."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response

from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.service import event_kind
from aigp_console_api.onboarding_contracts import (
    AllocationPayload,
    AllocationPolicy,
    ApplicationRegistration,
    ApplyPayload,
    ApprovalPayload,
    BindingSummary,
    DraftCreatePayload,
    EffectiveBindingSnapshot,
    MutationEnvelope,
    OnboardingDraft,
    OnboardingJob,
    OnboardingOperation,
    OnboardingPage,
    OperationEvent,
    OperationProjection,
    PlanCreatePayload,
    PlanProjection,
    ReconcilePayload,
    ServiceProjection,
    ValidatePayload,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]
PageSize = Annotated[int, Query(ge=1, le=100)]
PREFIX = "/v1/onboarding/applications/{application_ref}/environments/{environment}"


def register_onboarding_routes(app, service):
    app.state.onboarding_service = service
    from aigp_console_api.onboarding.platform import register_platform_registration_routes
    register_platform_registration_routes(app, service)
    from aigp_console_api.onboarding.environment_extension_routes import (
        register_environment_extension_routes,
    )
    register_environment_extension_routes(app, service)
    from aigp_console_api.onboarding.coordination_routes import register_coordination_routes
    register_coordination_routes(app, service)
    from aigp_console_api.onboarding.maintenance_routes import register_maintenance_routes
    register_maintenance_routes(app, service)

    @app.middleware("http")
    async def bounded_onboarding_input(request: Request, call_next):
        if request.url.path.startswith("/v1/onboarding/") and request.method in {"POST", "PUT", "PATCH"}:
            from fastapi.responses import JSONResponse
            try:
                raw = await request.body()
                parse_finite_json(raw)
            except (ValueError, UnicodeDecodeError):
                return JSONResponse(status_code=422, content={"detail": {
                    "code": "invalid_json", "message": "Use finite JSON within the supported size/depth bounds.",
                    "retriable": False, "owning_capability": "onboarding",
                }})
        return await call_next(request)

    @app.get("/v1/onboarding/allocation-policies", response_model=OnboardingPage[AllocationPolicy])
    def allocation_policies(principal: Principal):
        values = []
        for policy in service.policies:
            if policy.security_domain_ref != principal.identity.security_domain_id:
                continue
            try:
                principal.require("onboarding:allocate", policy.organisation_ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
                continue
            values.append(policy)
        if not values and "onboarding:allocate" not in principal.actions and "*" not in principal.actions:
            principal.require("onboarding:allocate")
        return {"items": values, "next_cursor": None}

    @app.post("/v1/onboarding/applications", response_model=ApplicationRegistration, status_code=201)
    def allocate(body: MutationEnvelope[AllocationPayload], principal: Principal, idempotency_key: Key):
        return service.allocate(principal, idempotency_key, body)

    @app.get("/v1/onboarding/applications", response_model=OnboardingPage[ApplicationRegistration])
    def applications(principal: Principal, scope_ref: str, limit: PageSize = 25, cursor: str | None = None):
        return service.applications(principal, scope_ref, limit=limit, cursor=cursor)

    @app.get("/v1/platform/services", response_model=OnboardingPage[ServiceProjection])
    def platform_services(principal: Principal, scope_ref: str,
                          limit: PageSize = 25, cursor: str | None = None):
        return service.services(principal, scope_ref, limit=limit, cursor=cursor)

    @app.get(PREFIX, response_model=BindingSummary)
    def binding(application_ref: str, environment: str, principal: Principal):
        current = service.resolve_scope(application_ref, environment, principal)
        return service.summary(current)

    @app.get(PREFIX + "/drafts", response_model=OnboardingPage[OnboardingDraft])
    def drafts(application_ref: str, environment: str, principal: Principal,
               limit: PageSize = 25, cursor: str | None = None):
        current = service.resolve_scope(application_ref, environment, principal)
        return service.page(principal, current.scope_ref, "draft", OnboardingDraft, limit=limit, cursor=cursor)

    @app.get(PREFIX + "/drafts/{draft_ref}", response_model=OnboardingDraft)
    def draft(application_ref: str, environment: str, draft_ref: str, principal: Principal):
        current = service.resolve_scope(application_ref, environment, principal)
        return service.record(current, "draft", draft_ref, OnboardingDraft)

    @app.post(PREFIX + "/drafts", response_model=OnboardingDraft, status_code=201)
    def create_draft(application_ref: str, environment: str, body: MutationEnvelope[DraftCreatePayload],
                     principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:draft")
        return service.create_draft(current, principal, idempotency_key, body)

    @app.patch(PREFIX + "/drafts/{draft_ref}", response_model=OnboardingDraft)
    def update_draft(application_ref: str, environment: str, draft_ref: str,
                     body: MutationEnvelope[DraftCreatePayload], principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:draft")
        return service.update_draft(current, draft_ref, principal, idempotency_key, body)

    @app.post(PREFIX + "/drafts/{draft_ref}/validate", response_model=EffectiveBindingSnapshot)
    def validate(application_ref: str, environment: str, draft_ref: str,
                 body: MutationEnvelope[ValidatePayload], principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:validate")
        return service.validate_draft(current, draft_ref, principal, idempotency_key, body)

    @app.post(PREFIX + "/plans", response_model=PlanProjection, status_code=201)
    def plan(application_ref: str, environment: str, body: MutationEnvelope[PlanCreatePayload],
             principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:plan")
        return service.create_plan(current, principal, idempotency_key, body)

    @app.get(PREFIX + "/plans/{plan_ref}", response_model=PlanProjection)
    def get_plan(application_ref: str, environment: str, plan_ref: str, principal: Principal):
        current = service.resolve_scope(application_ref, environment, principal)
        return service.plan_projection(current, plan_ref)

    @app.post(PREFIX + "/plans/{plan_ref}/approval", response_model=PlanProjection)
    def approve(application_ref: str, environment: str, plan_ref: str,
                body: MutationEnvelope[ApprovalPayload], principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:approve")
        return service.approve(current, plan_ref, principal, idempotency_key, body)

    @app.post(PREFIX + "/plans/{plan_ref}/apply", response_model=OnboardingOperation, status_code=202)
    def apply(application_ref: str, environment: str, plan_ref: str,
              body: MutationEnvelope[ApplyPayload], principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:apply")
        return service.apply(current, plan_ref, principal, idempotency_key, body)

    @app.get(PREFIX + "/operations/{operation_ref}", response_model=OperationProjection)
    def operation(application_ref: str, environment: str, operation_ref: str, principal: Principal):
        current = service.resolve_scope(application_ref, environment, principal)
        return service.operation_projection(current, operation_ref)

    @app.get(PREFIX + "/jobs/{job_ref}", response_model=OnboardingJob)
    def job(application_ref: str, environment: str, job_ref: str, principal: Principal):
        current = service.resolve_scope(application_ref, environment, principal)
        return service.record(current, "job", job_ref, OnboardingJob)

    @app.get(PREFIX + "/operations/{operation_ref}/events", response_model=OnboardingPage[OperationEvent])
    def events(application_ref: str, environment: str, operation_ref: str, principal: Principal,
               limit: PageSize = 25, cursor: str | None = None):
        current = service.resolve_scope(application_ref, environment, principal)
        service.record(current, "operation", operation_ref, OnboardingOperation)
        # Events are separately partitioned by operation; page cursors cannot be
        # reused to inspect another operation in the same application scope.
        kind = event_kind(operation_ref)
        return service.page(principal, current.scope_ref, kind, OperationEvent, limit=limit, cursor=cursor)

    @app.post(PREFIX + "/operations/{operation_ref}/reconcile", response_model=OnboardingOperation,
              status_code=202)
    def reconcile(application_ref: str, environment: str, operation_ref: str,
                  body: MutationEnvelope[ReconcilePayload], principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:reconcile")
        return service.reconcile(current, operation_ref, principal, idempotency_key, body)

    @app.post(PREFIX + "/activation-plans", response_model=PlanProjection, status_code=201)
    def activation_plan(application_ref: str, environment: str, body: MutationEnvelope[PlanCreatePayload],
                        principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:plan")
        return service.create_plan(current, principal, idempotency_key, body, required_purpose="activation")

    @app.post(PREFIX + "/retirement-plans", response_model=PlanProjection, status_code=201)
    def retirement_plan(application_ref: str, environment: str, body: MutationEnvelope[PlanCreatePayload],
                        principal: Principal, idempotency_key: Key):
        current = service.resolve_scope(application_ref, environment, principal, action="onboarding:retire-plan")
        return service.create_plan(current, principal, idempotency_key, body, required_purpose="retirement")

    @app.get(PREFIX + "/artifacts/{artifact_ref}", response_class=Response, responses={
        200: {"description": "Verified immutable artifact bytes; the descriptor determines Content-Type.",
              "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}},
    })
    def artifact(application_ref: str, environment: str, artifact_ref: str, principal: Principal):
        current = service.resolve_scope(application_ref, environment, principal)
        descriptor, content = service.artifact(current, artifact_ref, principal)
        return Response(content, media_type=descriptor.media_type,
                        headers={"ETag": '"' + descriptor.digest + '"',
                                 "X-Content-Type-Options": "nosniff",
                                 "Content-Disposition": "attachment"})
