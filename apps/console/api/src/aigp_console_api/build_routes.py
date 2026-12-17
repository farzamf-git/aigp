"""Build targets, nominations, systems, candidates and CI routes."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, status
from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api import (
    build_package,
    enterprise,
    operations,
)
from aigp_console_api.auth import ConsolePrincipal, development_auth, resolve_principal
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ConsoleDeploymentTarget,
    ConsoleJob,
    Reference,
    ReleaseCandidate,
    SystemValidation,
)
from aigp_console_api.enterprise_contracts import (
    CandidateNomination,
    NominationRequest,
)
from aigp_console_api.hookup_routes import latest_ref
from aigp_console_api.operations_contracts import (
    BuildSetupProjection,
    BuildSetupUpdate,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


# Run the local composition validation of a system.
class TestRequest(ImmutableSchema):
    mode: Literal["local"] = Field(default="local", description="Composition validation only. Workload tests run through the adopter CI worker.")


# Submit a system to the adopter CI worker.
class CIRunRequest(ImmutableSchema):
    source_provider_ref: str = Field(default="repository", min_length=1, max_length=128)


# The CI job and, once certified, its release candidate.
class CIRunResponse(ImmutableSchema):
    job: ConsoleJob
    candidate: ReleaseCandidate | None = None


# Bind a system to a control profile.
class BindControlRequest(ImmutableSchema):
    profile_ref: Reference



_STAGE = r"^[A-Za-z_][A-Za-z0-9_]{0,63}$"


def build_router(state, access, build, *, package_reader=None) -> APIRouter:
    """Routes of the Build plane: systems, tests, CI runs, packages and Memory."""
    if package_reader is None:
        package_reader = build_package.reader_from_environment()
    authorize_scope = access.authorize_scope
    permitted_scope = access.permitted_scope
    authorize_job = access.authorize_job
    router = APIRouter()

    @router.get("/v1/build/targets", response_model=list[ConsoleDeploymentTarget])
    def build_targets(principal: Principal):
        principal.require("build:read")
        return [target for target in state.targets.values()
                if permitted_scope(principal, "build:read", target.application_ref)
                and permitted_scope(principal, "build:read", target.environment)]

    @router.post("/v1/build/nominations", response_model=CandidateNomination, status_code=201)
    def nominate_candidate(request: NominationRequest, principal: Principal,
                           idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None):
        principal.require("build:nominate")
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key is required.")
        target = state.targets.get(request.target_ref)
        if target is None:
            raise HTTPException(404, "Deployment target not found.")
        authorize_scope(principal, "build:nominate", target.application_ref)
        authorize_scope(principal, "build:nominate", target.environment)
        return enterprise.nominate(state, request.candidate_ref, request.target_ref,
                                   principal.identity.subject_key, idempotency_key)

    @router.get("/v1/build/nominations", response_model=list[CandidateNomination])
    def build_nominations(principal: Principal):
        principal.require("build:read")
        return sorted([item for item in state.nominations.values()
                       if permitted_scope(principal, "build:read", item.application_ref)
                       and permitted_scope(principal, "build:read", item.environment)],
                      key=lambda item: item.nominated_at, reverse=True)

    @router.get("/v1/build/systems/{system_ref:path}/setup", response_model=BuildSetupProjection)
    def build_setup(system_ref: str, principal: Principal):
        principal.require("build:read")
        system = state.systems.get(system_ref)
        if system is None:
            raise HTTPException(404, "System not found.")
        authorize_scope(principal, "build:read", system.application_ref)
        return operations.build_projection(state, system)

    @router.put("/v1/build/systems/{system_ref:path}/setup", response_model=BuildSetupProjection)
    def update_build_setup(system_ref: str, request: BuildSetupUpdate, principal: Principal):
        principal.require("build:edit")
        system = state.systems.get(system_ref)
        if system is None:
            raise HTTPException(404, "System not found.")
        authorize_scope(principal, "build:edit", system.application_ref)
        return operations.save_build_setup(state, system, request, principal.identity.subject_key)

    @router.post("/v1/build/systems/{system_ref:path}/bind-control", response_model=AgenticSystemManifest)
    def bind_system_control(system_ref: str, request: BindControlRequest, principal: Principal):
        principal.require("build:edit")
        system = state.systems.get(system_ref)
        if system is None:
            raise HTTPException(404, "System not found.")
        authorize_scope(principal, "build:edit", system.application_ref)
        profile = state.profiles.get(request.profile_ref)
        activation = state.activations.get(system.application_ref)
        if not profile or not activation or activation.profile_ref != profile.ref:
            raise HTTPException(409, "Select the active application Control profile.")
        return build.save(system.model_copy(update={"control_profile_ref": profile.ref, "control_profile_digest": profile.digest}))

    @router.post("/v1/build/systems", response_model=AgenticSystemManifest, status_code=201)
    def save_system(
        manifest: AgenticSystemManifest,
        principal: Principal,
    ) -> AgenticSystemManifest:
        authorize_scope(principal, "build:edit", manifest.application_ref)
        activation = state.activations.get(manifest.application_ref)
        if activation and (activation.profile_ref, activation.digest) != (
            manifest.control_profile_ref, manifest.control_profile_digest,
        ):
            raise HTTPException(422, "Build cannot change universal Control bindings. Select the active profile.")
        profile = state.profiles.get(manifest.control_profile_ref)
        if profile:
            enterprise.assert_profile_governance(state, profile, application_ref=manifest.application_ref)
        current = state.systems.get(manifest.system_ref)
        if current:
            authorize_scope(principal, "build:edit", current.application_ref)
            if current.application_ref != manifest.application_ref:
                raise HTTPException(409, "A system cannot change its owning scope.")
        return build.save(manifest)

    @router.get("/v1/build/systems", response_model=list[AgenticSystemManifest])
    def list_systems(principal: Principal) -> list[AgenticSystemManifest]:
        principal.require("build:read")
        return [
            item
            for item in state.systems.values()
            if permitted_scope(principal, "build:read", item.application_ref)
        ]

    @router.get("/v1/build/systems/{system_ref:path}", response_model=AgenticSystemManifest)
    def get_system(system_ref: str, principal: Principal) -> AgenticSystemManifest:
        principal.require("build:read")
        manifest = state.systems.get(system_ref)
        if manifest is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "system manifest not found")
        authorize_scope(principal, "build:read", manifest.application_ref)
        return manifest

    @router.post("/v1/build/systems/{system_ref:path}/validate", response_model=SystemValidation)
    def validate_system(system_ref: str, principal: Principal) -> SystemValidation:
        principal.require("build:test")
        manifest = state.systems.get(system_ref)
        if manifest is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "system manifest not found")
        authorize_scope(principal, "build:test", manifest.application_ref)
        return build.validate(system_ref)

    @router.post("/v1/build/systems/{system_ref:path}/test", response_model=ConsoleJob)
    def test_system(
        system_ref: str,
        request: TestRequest,
        principal: Principal,
    ) -> ConsoleJob:
        principal.require("build:test")
        if request.mode not in {"local", "sandbox"}:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "unsupported test mode")
        manifest = state.systems.get(system_ref)
        if manifest is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "system manifest not found")
        authorize_scope(principal, "build:test", manifest.application_ref)
        return build.test(system_ref, requested_by_ref=principal.identity.subject_key)

    @router.post("/v1/build/systems/{system_ref:path}/ci-runs", response_model=CIRunResponse)
    def submit_ci(
        system_ref: str,
        request: CIRunRequest,
        principal: Principal,
        idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None,
    ) -> CIRunResponse:
        principal.require("build:submit-ci")
        if not idempotency_key:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Idempotency-Key is required for mutations",
            )
        manifest = state.systems.get(system_ref)
        if manifest is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "system manifest not found")
        authorize_scope(principal, "build:submit-ci", manifest.application_ref)
        source_revision = state.source_revisions.get(request.source_provider_ref)
        if source_revision is None:
            if not development_auth():
                raise HTTPException(422, "Source provider has no adopter-resolved revision.")
            source_revision = f"{request.source_provider_ref}:{manifest.digest}"
        job, candidate = build.submit_ci(
            system_ref,
            requested_by_ref=principal.identity.subject_key,
            source_revision=source_revision,
            idempotency_key=idempotency_key,
        )
        return CIRunResponse(job=job, candidate=candidate)

    @router.get("/v1/build/candidates", response_model=list[ReleaseCandidate])
    def list_candidates(
        principal: Principal,
        application_ref: str | None = Query(default=None),
    ) -> list[ReleaseCandidate]:
        principal.require("build:read")
        if application_ref is not None:
            authorize_scope(principal, "build:read", application_ref)
            scope = state.scopes.get(application_ref)
            if scope is None or scope.scope_type != "application":
                raise HTTPException(403, "An authorized registered application scope is required.")
        return [
            candidate
            for candidate in state.candidates.values()
            if candidate.candidate_ref not in state.archives
            and (
                (system := state.candidate_systems.get(candidate.candidate_ref) or state.systems.get(candidate.system_ref)) is not None
                and (application_ref is None or system.application_ref == application_ref)
                and permitted_scope(principal, "build:read", system.application_ref)
            )
        ]

    @router.get("/v1/build/candidates/{candidate_ref:path}", response_model=ReleaseCandidate)
    def get_candidate(candidate_ref: str, principal: Principal) -> ReleaseCandidate:
        principal.require("build:read")
        candidate = state.candidates.get(candidate_ref)
        if candidate is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "release candidate not found")
        system = state.candidate_systems.get(candidate.candidate_ref) or state.systems.get(candidate.system_ref)
        if system is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "candidate system is unavailable")
        authorize_scope(principal, "build:read", system.application_ref)
        return candidate

    def approved_hookup(use_case_ref: str, stage: str, principal: ConsolePrincipal):
        """The approved record for a use case's stage: the hook-up the latest pointer names (set on approve)."""
        principal.require("build:read")
        pointer = state.hookups.get(latest_ref(use_case_ref, stage))
        document = None if pointer is None else state.hookups.get(pointer.attributes["hookup_ref"])
        if document is None:
            raise HTTPException(404, "No approved hook-up for this use case and stage.")
        authorize_scope(principal, "build:read", document.attributes["application_ref"])
        if package_reader is None:
            raise HTTPException(503, "Package and Memory reads are not configured in this environment.")
        return document

    def answer(read):
        try:
            return read()
        except build_package.PackageRefused as error:
            raise HTTPException(409, str(error)) from error
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except build_package.AwsReadError as error:
            raise HTTPException(502, str(error)) from error  # AWS's code and message, unmasked

    @router.get("/v1/build/use-cases/{use_case_ref}/stages/{stage}/package", response_model=build_package.PackageView)
    def build_package_view(use_case_ref: str, stage: Annotated[str, Path(pattern=_STAGE)], principal: Principal):
        document = approved_hookup(use_case_ref, stage, principal)
        return answer(lambda: build_package.package_view(package_reader, document))

    @router.get("/v1/build/use-cases/{use_case_ref}/stages/{stage}/memory", response_model=build_package.MemoryView)
    def build_memory_view(use_case_ref: str, stage: Annotated[str, Path(pattern=_STAGE)], principal: Principal):
        document = approved_hookup(use_case_ref, stage, principal)
        return answer(lambda: build_package.memory_view(package_reader, document))

    @router.post("/v1/build/use-cases/{use_case_ref}/stages/{stage}/memory/strategy-drafts",
                 response_model=build_package.StrategyDraft)
    def draft_memory_strategy(use_case_ref: str, stage: Annotated[str, Path(pattern=_STAGE)],
                              request: build_package.StrategyDraftRequest, principal: Principal):
        """Drafts the kit change only: Memory strategies are the kit's; this route mutates nothing."""
        principal.require("build:edit")
        document = approved_hookup(use_case_ref, stage, principal)
        authorize_scope(principal, "build:edit", document.attributes["application_ref"])
        return answer(lambda: build_package.strategy_draft(package_reader, document, request))

    @router.get("/v1/build/ci-runs/{run_ref}", response_model=ConsoleJob)
    def get_ci_run(run_ref: str, principal: Principal) -> ConsoleJob:
        principal.require("build:read")
        job = state.jobs.get(run_ref)
        if job is None or job.kind != "ci":
            raise HTTPException(status.HTTP_404_NOT_FOUND, "CI run not found")
        authorize_job(principal, job)
        return job

    return router
