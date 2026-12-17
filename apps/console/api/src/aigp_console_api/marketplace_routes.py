"""Closed, scoped catalogue commands; no unauthenticated discovery or downloads."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.marketplace import canonical, digest, service_from_environment
from aigp_console_api.marketplace_contracts import (
    AssetTransition,
    BindProject,
    CatalogueArtifact,
    CataloguePage,
    CatalogueVersion,
    DeveloperOptions,
    EditProject,
    GenerateProject,
    GenerationSummary,
    ProjectGeneration,
    PublishAsset,
    UpgradePreview,
)
from aigp_console_api.onboarding_contracts import MutationEnvelope, OnboardingPage

PREFIX = "/v1/marketplace/applications/{application_ref}/environments/{environment}"
Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


def register_marketplace_routes(app, onboarding, state):
    service = service_from_environment(onboarding, state)
    state.marketplace_service = service
    app.state.marketplace_service = service
    router = APIRouter(prefix=PREFIX, tags=["Governed marketplace and developer kit"])

    @app.middleware("http")
    async def bounded_marketplace_json(request: Request, call_next):
        if request.url.path.startswith("/v1/marketplace/") and request.method in {"POST", "PATCH", "PUT"}:
            from fastapi import HTTPException
            from starlette.responses import JSONResponse

            from aigp_console_api.onboarding.canonical import parse_finite_json
            try:
                # Starlette caches the body for the router; finite parser rejects
                # duplicate keys, invalid numbers and oversized/deep JSON.
                parse_finite_json(await request.body(), maximum_bytes=3 * 1_048_576)
            except (ValueError, HTTPException):
                return JSONResponse(status_code=422, content={"detail": {
                    "code": "invalid_marketplace_json", "message": "Provide a bounded, finite JSON object with unique fields."}})
        return await call_next(request)

    @router.get("/options", response_model=DeveloperOptions)
    def options(application_ref: str, environment: str, principal: Principal):
        scope = service.scope(application_ref, environment, principal)
        return service.options(scope, principal)

    @router.get("/assets", response_model=CataloguePage)
    def catalogue(application_ref: str, environment: str, principal: Principal,
                  limit: Annotated[int, Query(ge=1, le=100)] = 30,
                  cursor: str | None = None,
                  state: Literal["draft", "submitted", "quarantined", "approved", "deprecated", "revoked"] | None = None,
                  kind: Literal["project_template", "component", "workflow", "evaluation_pack", "configuration_pack", "framework_adapter"] | None = None,
                  owner: Annotated[str | None, Query(max_length=512)] = None):
        scope = service.scope(application_ref, environment, principal)
        return service.list_assets(scope, limit=limit, cursor=cursor, state=state, kind=kind, owner=owner)

    @router.post("/assets", response_model=CatalogueVersion, status_code=201)
    def publish(application_ref: str, environment: str, principal: Principal,
                key: Key, envelope: MutationEnvelope[PublishAsset]):
        scope = service.scope(application_ref, environment, principal, "marketplace:publish")
        return service.publish(scope, principal, key, envelope)

    @router.get("/assets/{asset_version_ref}", response_model=CatalogueVersion)
    def asset(application_ref: str, environment: str, asset_version_ref: str, principal: Principal):
        scope = service.scope(application_ref, environment, principal)
        return service.record(scope, "marketplace-asset", asset_version_ref, CatalogueVersion)

    @router.get("/assets/{asset_version_ref}/artifact", response_model=CatalogueArtifact)
    def artifact(application_ref: str, environment: str, asset_version_ref: str, principal: Principal):
        scope = service.scope(application_ref, environment, principal, "marketplace:download")
        row = service.record(scope, "marketplace-asset", asset_version_ref, CatalogueVersion)
        raw = service.repository.get_artifact(scope.scope_ref, row.artifact)
        return CatalogueArtifact(artifact=row.artifact, content=raw.decode("utf-8"))

    @router.post("/assets/{asset_version_ref}/lifecycle", response_model=CatalogueVersion)
    def transition(application_ref: str, environment: str, asset_version_ref: str, principal: Principal,
                   key: Key, envelope: MutationEnvelope[AssetTransition]):
        action = "marketplace:publish" if envelope.payload.state == "submitted" else "marketplace:review"
        scope = service.scope(application_ref, environment, principal, action)
        if envelope.subject_ref != asset_version_ref:
            from aigp_console_api.marketplace import fail
            fail("Command subject must equal the selected immutable asset version.")
        return service.transition(scope, principal, key, envelope, asset_version_ref)

    @router.get("/generations", response_model=OnboardingPage[GenerationSummary])
    def generations(application_ref: str, environment: str, principal: Principal,
                    limit: Annotated[int, Query(ge=1, le=100)] = 25, cursor: str | None = None):
        scope = service.scope(application_ref, environment, principal)
        from aigp_console_api.onboarding_contracts import content_digest
        query_digest = content_digest("marketplace-generations")
        after = service.onboarding.cursors.decode(cursor, scope=scope.scope_ref, kind="marketplace-generation", filter_digest=query_digest) if cursor else None
        rows, next_key = service.repository.page(scope.scope_ref, "marketplace-generation", ProjectGeneration, limit=limit, after=after)
        next_cursor = service.onboarding.cursors.encode(scope=scope.scope_ref, kind="marketplace-generation", filter_digest=query_digest, after=next_key) if next_key else None
        return OnboardingPage(items=tuple(GenerationSummary(ref=row.ref, scope_ref=row.scope_ref,
            revision=row.revision, system_ref=row.system_ref, project_name=row.spec.project_name,
            bundle_digest=row.bundle.bundle_digest, edited_digest=row.edited_digest,
            source_revision=row.source_revision, asset_lock=row.bundle.asset_lock,
            previous_generation_ref=row.previous_generation_ref, created_at=row.created_at)
            for row in rows), next_cursor=next_cursor)

    @router.post("/generations", response_model=ProjectGeneration, status_code=201)
    def generate_project(application_ref: str, environment: str, principal: Principal, key: Key,
                         envelope: MutationEnvelope[GenerateProject]):
        scope = service.scope(application_ref, environment, principal, "marketplace:generate")
        principal.require("build:edit", scope.scope_ref)
        principal.require("marketplace:download", scope.scope_ref)
        return service.generate_project(scope, principal, key, envelope)

    @router.get("/generations/{generation_ref}", response_model=ProjectGeneration)
    def generation(application_ref: str, environment: str, generation_ref: str, principal: Principal):
        scope = service.scope(application_ref, environment, principal, "marketplace:download")
        return service.record(scope, "marketplace-generation", generation_ref, ProjectGeneration)

    @router.get("/generations/{generation_ref}/artifact", response_class=Response,
                responses={200: {"content": {"application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}}}}})
    def generated_artifact(application_ref: str, environment: str, generation_ref: str, principal: Principal):
        scope = service.scope(application_ref, environment, principal, "marketplace:download")
        row = service.record(scope, "marketplace-generation", generation_ref, ProjectGeneration)
        payload = {"files": [file.model_dump(mode="json") for file in (row.edited_files or row.bundle.files)],
                   "file_digests": row.edited_file_digests or row.bundle.file_digests,
                   "bundle_digest": row.bundle.bundle_digest, "edited_digest": row.edited_digest}
        raw = canonical(payload)
        return Response(content=raw, media_type="application/octet-stream", headers={
            "Content-Disposition": 'attachment; filename="aigp-project.json"',
            "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "ETag": '"' + digest(raw) + '"',
            "X-AIGP-Artifact-Digest": digest(raw), "X-AIGP-Artifact-Size": str(len(raw)),
            "X-AIGP-Generation-Revision": str(row.revision),
        })

    @router.patch("/generations/{generation_ref}", response_model=ProjectGeneration)
    def edit(application_ref: str, environment: str, generation_ref: str, principal: Principal, key: Key,
             envelope: MutationEnvelope[EditProject]):
        scope = service.scope(application_ref, environment, principal, "marketplace:generate")
        principal.require("build:edit", scope.scope_ref)
        principal.require("marketplace:download", scope.scope_ref)
        if envelope.subject_ref != generation_ref:
            from aigp_console_api.marketplace import fail
            fail("Command subject must equal the selected generated project.")
        return service.edit_project(scope, principal, key, envelope, generation_ref)

    @router.post("/generations/{generation_ref}/source", response_model=ProjectGeneration)
    def bind(application_ref: str, environment: str, generation_ref: str, principal: Principal, key: Key,
             envelope: MutationEnvelope[BindProject]):
        scope = service.scope(application_ref, environment, principal, "marketplace:generate")
        principal.require("build:edit", scope.scope_ref)
        principal.require("marketplace:download", scope.scope_ref)
        if envelope.subject_ref != generation_ref:
            from aigp_console_api.marketplace import fail
            fail("Command subject must equal the selected generated project.")
        return service.bind_project(scope, principal, key, envelope, generation_ref)

    @router.get("/generations/{generation_ref}/upgrade", response_model=UpgradePreview)
    def upgrade(application_ref: str, environment: str, generation_ref: str, principal: Principal,
                asset_version_ref: str):
        scope = service.scope(application_ref, environment, principal)
        return service.upgrade(scope, generation_ref, asset_version_ref)

    app.include_router(router)
    return service
