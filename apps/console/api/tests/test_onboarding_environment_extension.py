"""Controlled API/state tests; environment allocation is not native traffic acceptance."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aigp_console_api.auth import DevelopmentPrincipalResolver, resolve_principal
from aigp_console_api.onboarding.environment_extension_contracts import EnvironmentExtensionPayload
from aigp_console_api.onboarding.routes import register_onboarding_routes
from aigp_console_api.onboarding.service import INDEX_SCOPE, OnboardingService, binding_key
from aigp_console_api.onboarding_contracts import (
    AllocationPayload,
    AllocationPolicy,
    ApplicationAdmission,
    ApplicationRegistration,
    MutationEnvelope,
    ScopeBindingIndex,
    changed,
)
from aigp_console_api.onboarding_repository import MemoryOnboardingRepository

ORG = "organisation:controlled"
APP = "application:controlled"
DOMAIN = "security-domain:local"
PROD = "environment:production"
VALIDATION = "environment:validation"
PROD_SCOPE = "application-environment:controlled-production"
VALIDATION_SCOPE = "application-environment:controlled-validation"
DIGEST = "sha256:" + "1" * 64


def principal(actions="*", scopes="*"):
    return asyncio.run(DevelopmentPrincipalResolver()(actions=actions, scopes=scopes))


def policy(environment, scope, **changes):
    document = dict(
        policy_ref="policy:" + environment, organisation_ref=ORG,
        application_ref=APP, scope_ref=scope, environment=environment,
        security_domain_ref=DOMAIN, permitted_owner_refs=("owner:controlled",),
        permitted_repository_refs=("repository:controlled",),
        permitted_data_classification_refs=("classification:synthetic",),
        platform_baseline_ref="control:controlled", platform_baseline_version=1,
        platform_baseline_digest=DIGEST, source_policy_ref="source-policy:controlled",
    )
    return AllocationPolicy.model_validate({**document, **changes})


def fixture():
    repo = MemoryOnboardingRepository()
    policies = (policy(PROD, PROD_SCOPE), policy(VALIDATION, VALIDATION_SCOPE))
    service = OnboardingService(repo, policies=policies)
    user = principal()
    application = service.allocate(user, "initial-allocation", MutationEnvelope[AllocationPayload](
        schema_version="aigp.onboarding.v1", expected_revision=0,
        payload=AllocationPayload(
            organisation_ref=ORG, display_name="Controlled application",
            use_case_ref="use-case:controlled", owner_ref="owner:controlled",
            security_domain_ref=DOMAIN, data_classification_ref="classification:synthetic",
            source_repository_ref="repository:controlled", environment_refs=(PROD,),
            allocation_policy_refs=(policies[0].policy_ref,),
        ),
    ))
    return service, repo, user, application


def command(application, *, environments=(VALIDATION,), policy_refs=None, revision=None, subject=None):
    return MutationEnvelope[EnvironmentExtensionPayload](
        schema_version="aigp.onboarding.v1",
        expected_revision=application.revision if revision is None else revision,
        subject_ref=application.ref if subject is None else subject,
        payload=EnvironmentExtensionPayload(
            organisation_ref=ORG, environment_refs=environments,
            allocation_policy_refs=policy_refs or tuple("policy:" + item for item in environments),
        ),
    )


def denied(call, code=None):
    with pytest.raises(HTTPException) as caught:
        call()
    if code:
        assert caught.value.detail["code"] == code
    return caught.value


def test_extension_updates_only_registration_and_creates_quarantined_environment_records():
    service, repo, user, application = fixture()
    before = dict(repo.records)
    accepted = service.extend_environments(APP, user, "extend-validation", command(application))
    assert accepted.ref == APP and accepted.revision == 2
    assert accepted.environment_refs == (PROD, VALIDATION)
    for field in ("organisation_ref", "application_ref", "display_name", "owner_ref",
                  "source_repository_ref", "security_domain_ref", "data_classification_ref",
                  "registration_state", "created_at", "created_by_ref"):
        assert getattr(accepted, field) == getattr(application, field)
    for key, original in before.items():
        if key != (ORG, "application", APP):
            assert repo.records[key] == original
    binding = service.resolve_scope(APP, VALIDATION, user)
    assert binding.scope_ref == VALIDATION_SCOPE and binding.desired_generation == 1
    assert binding.service_allocations == ()
    assert binding.workspace_metadata.owner_ref == application.owner_ref
    admission = repo.get(VALIDATION_SCOPE, "admission", binding.admission_ref, ApplicationAdmission)
    assert admission.state == "quarantined"
    assert admission.active_release_binding_ref is None
    assert admission.verification_refs == ()
    assert admission.last_transition_reason == "environment_extension_quarantined"
    new_keys = set(repo.records) - set(before)
    assert len(new_keys) == 4  # binding, admission, exact scope index and idempotent command
    assert all(key[1] not in {"operation", "effect", "grant", "target-fence", "dispatch-outbox"} for key in new_keys)


def test_extension_preserves_unresolved_operation_effect_global_fence_and_obligation_records():
    from apps.console.api.tests.test_onboarding_lifecycle import prepared_operation
    from aigp_console_api.onboarding.executor import OnboardingExecutor, Uncertain

    service, repo, user, binding, operation, adapter, authority, _ = prepared_operation(
        adapter_result=Uncertain("unknown_original_request"))
    OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    application = repo.get("organisation:controlled", "application", "application:controlled", ApplicationRegistration)
    service.policies = (*service.policies, policy(VALIDATION, VALIDATION_SCOPE))
    before = dict(repo.records)
    starts = adapter.starts
    service.extend_environments(APP, user, "extend-while-uncertain", command(application))
    for key, content in before.items():
        if key != (ORG, "application", APP):
            assert repo.records[key] == content
    assert adapter.starts == starts == 1
    assert repo.get(ORG, "application", APP, ApplicationRegistration).revision == 2


def test_idempotency_replays_original_reply_after_later_extensions_and_rejects_changed_command():
    service, repo, user, application = fixture()
    request = command(application)
    first = service.extend_environments(APP, user, "first-extension", request)
    staging = "environment:staging"
    service.policies = (*service.policies, policy(staging, "application-environment:controlled-staging"))
    second = service.extend_environments(APP, user, "second-extension",
                                        command(first, environments=(staging,)))
    assert second.revision == 3
    assert service.extend_environments(APP, user, "first-extension", request) == first
    denied(lambda: service.extend_environments(APP, user, "first-extension",
                                               command(first, environments=(staging,))), "idempotency_conflict")
    denied(lambda: service.extend_environments(APP, user, "stale-key", request), "revision_conflict")


@pytest.mark.parametrize("missing", [ORG, APP, VALIDATION, VALIDATION_SCOPE])
def test_every_organisation_application_environment_and_composite_action_grant_is_required(missing):
    service, repo, _, application = fixture()
    scopes = ",".join(item for item in (ORG, APP, VALIDATION, VALIDATION_SCOPE) if item != missing)
    user = principal(actions="onboarding:allocate", scopes=scopes)
    before = dict(repo.records)
    error = denied(lambda: service.extend_environments(APP, user, "denied-extension", command(application)))
    assert error.status_code == 403 and repo.records == before


def test_action_specific_scope_authority_is_checked_again_even_for_idempotent_reply():
    service, repo, user, application = fixture()
    request = command(application)
    service.extend_environments(APP, user, "extend", request)
    revoked = replace(user, action_scope_refs={"onboarding:allocate": frozenset({ORG, APP, VALIDATION})})
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, revoked, "extend", request), "scope_denied")
    assert repo.records == before


def test_cached_command_must_still_name_the_exact_url_application_subject():
    service, repo, user, application = fixture()
    request = command(application)
    accepted = service.extend_environments(APP, user, "accepted-extension", request)
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "accepted-extension",
                                               command(application, subject="application:foreign")), "revision_conflict")
    denied(lambda: service.extend_environments(APP, user, "accepted-extension",
                                               command(application, revision=0)), "revision_conflict")
    assert service.extend_environments(APP, user, "accepted-extension", request) == accepted
    assert repo.records == before


def test_read_only_roles_and_foreign_security_domain_cannot_extend_application():
    service, repo, user, application = fixture()
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, principal(actions="onboarding:read"), "read-only",
                                               command(application)), "action_denied")
    foreign = replace(user, identity=user.identity.model_copy(update={"security_domain_id": "security-domain:foreign"}))
    denied(lambda: service.extend_environments(APP, foreign, "foreign", command(application)), "action_denied")
    assert repo.records == before


@pytest.mark.parametrize("mismatch", [
    {"application_ref": "application:foreign"},
    {"organisation_ref": "organisation:foreign"},
    {"security_domain_ref": "security-domain:foreign"},
    {"permitted_owner_refs": ("owner:foreign",)},
    {"permitted_repository_refs": ("repository:foreign",)},
    {"permitted_data_classification_refs": ("classification:foreign",)},
    {"scope_ref": None},
])
def test_new_environment_policy_requires_exact_persisted_application_ownership(mismatch):
    service, repo, user, application = fixture()
    service.policies = (service.policies[0], policy(VALIDATION, VALIDATION_SCOPE, **mismatch))
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "wrong-policy", command(application)),
           "allocation_policy_denied")
    assert repo.records == before


@pytest.mark.parametrize("invalid_values", [
    {"environment_refs": (VALIDATION, VALIDATION), "allocation_policy_refs": ("policy:1", "policy:2")},
    {"environment_refs": (VALIDATION, "environment:staging"), "allocation_policy_refs": ("policy:1", "policy:1")},
    {"environment_refs": (VALIDATION,), "allocation_policy_refs": ()},
    {"environment_refs": (VALIDATION,), "allocation_policy_refs": ("policy:1", "policy:2")},
    {"environment_refs": (), "allocation_policy_refs": ()},
])
def test_contract_rejects_duplicate_empty_or_implicit_policy_choices(invalid_values):
    with pytest.raises(ValidationError):
        EnvironmentExtensionPayload(organisation_ref=ORG, **invalid_values)


def test_existing_environment_retired_application_or_reused_production_scope_is_rejected():
    service, repo, user, application = fixture()
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "existing-environment",
                                               command(application, environments=(PROD,))), "allocation_scope_conflict")
    assert repo.records == before
    service.policies = (service.policies[0], policy(VALIDATION, PROD_SCOPE))
    denied(lambda: service.extend_environments(APP, user, "same-scope", command(application)), "allocation_scope_conflict")
    assert repo.records == before
    retired = changed(application, "actor:controlled", registration_state="retired")
    repo.replace(ORG, "application", APP, retired, application.revision)
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "retired", command(retired)))
    assert repo.records == before


def test_ambiguous_approved_policy_ids_are_rejected_without_an_implicit_choice():
    service, repo, user, application = fixture()
    service.policies = (*service.policies, policy(VALIDATION, "scope:another-validation"))
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "ambiguous-policy", command(application)),
           "allocation_policy_denied")
    assert repo.records == before


def test_corrupt_old_index_or_binding_cannot_authorize_a_new_allocation():
    service, repo, user, application = fixture()
    index = repo.get(INDEX_SCOPE, "binding-index", binding_key(APP, PROD), ScopeBindingIndex)
    foreign = changed(index, "actor:controlled", application_ref="application:foreign")
    repo.replace(INDEX_SCOPE, "binding-index", index.ref, foreign, index.revision)
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "foreign-index", command(application)))
    assert repo.records == before


def test_parallel_extensions_have_one_cas_winner_and_no_partial_loser_records():
    service, repo, user, application = fixture()
    staging = "environment:staging"
    service.policies = (*service.policies, policy(staging, "application-environment:controlled-staging"))
    original = repo.transaction
    barrier = Barrier(2)

    def simultaneous(writes):
        if any(write.kind == "application" and write.expected_revision == 1 for write in writes):
            barrier.wait(timeout=5)
        return original(writes)

    repo.transaction = simultaneous

    def invoke(environment):
        try:
            return service.extend_environments(APP, user, "parallel-" + environment,
                                               command(application, environments=(environment,)))
        except HTTPException as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(invoke, (VALIDATION, staging)))
    accepted = [value for value in outcomes if isinstance(value, ApplicationRegistration)]
    rejected = [value for value in outcomes if isinstance(value, HTTPException)]
    assert len(accepted) == len(rejected) == 1 and rejected[0].status_code == 409
    winner = accepted[0].environment_refs[-1]
    loser = staging if winner == VALIDATION else VALIDATION
    assert service.resolve_scope(APP, winner, user).environment == winner
    denied(lambda: service.resolve_scope(APP, loser, user), "resource_unavailable")
    assert not any(key[1] == "command" and loser in value.decode()
                   for key, value in repo.records.items())


def test_concurrent_old_ownership_change_fails_the_whole_extension_transaction():
    service, repo, user, application = fixture()
    production = service.resolve_scope(APP, PROD, user)
    original = repo.transaction
    altered = False

    def ownership_race(writes):
        nonlocal altered
        if not altered and any(write.kind == "application" and write.expected_revision == 1 for write in writes):
            altered = True
            repo.replace(PROD_SCOPE, "binding", production.ref,
                         changed(production, "actor:other-owner", desired_generation=2), production.revision)
        return original(writes)

    repo.transaction = ownership_race
    denied(lambda: service.extend_environments(APP, user, "ownership-race", command(application)), "revision_conflict")
    assert repo.get(ORG, "application", APP, ApplicationRegistration) == application
    denied(lambda: service.resolve_scope(APP, VALIDATION, user), "resource_unavailable")


def test_existing_global_index_collision_rolls_back_registration_and_new_scope_records():
    service, repo, user, application = fixture()
    existing = repo.get(INDEX_SCOPE, "binding-index", binding_key(APP, PROD), ScopeBindingIndex)
    index_ref = binding_key(APP, VALIDATION)
    occupied = existing.model_copy(update={
        "ref": index_ref, "environment": VALIDATION,
        "binding_scope_ref": "application-environment:foreign",
    })
    repo.insert(INDEX_SCOPE, "binding-index", index_ref, occupied)
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "occupied-index", command(application)), "revision_conflict")
    assert repo.records == before


def test_multi_environment_extension_is_atomic_and_the_total_inventory_is_bounded():
    service, repo, user, application = fixture()
    staging = "environment:staging"
    service.policies = (*service.policies, policy(staging, "application-environment:controlled-staging"))
    updated = service.extend_environments(APP, user, "two-new-environments",
                                         command(application, environments=(VALIDATION, staging)))
    assert updated.environment_refs == (PROD, VALIDATION, staging)
    assert service.resolve_scope(APP, VALIDATION, user).scope_ref == VALIDATION_SCOPE
    assert service.resolve_scope(APP, staging, user).scope_ref == "application-environment:controlled-staging"
    service, repo, user, application = fixture()
    environments = tuple(f"environment:controlled-{index}" for index in range(32))
    service.policies = (*service.policies, *(policy(environment, f"scope:controlled-{index}")
                                           for index, environment in enumerate(environments)))
    before = dict(repo.records)
    denied(lambda: service.extend_environments(APP, user, "excess-total",
                                               command(application, environments=environments)))
    assert repo.records == before


def test_http_extension_is_typed_occ_and_cannot_include_admission_or_business_fields():
    service, repo, user, application = fixture()
    app = FastAPI()
    app.dependency_overrides[resolve_principal] = lambda: user
    register_onboarding_routes(app, service)
    client = TestClient(app)
    endpoint = "/v1/onboarding/applications/" + APP + "/environments"
    response = client.post(endpoint, json=command(application).model_dump(mode="json"),
                           headers={"Idempotency-Key": "http-extension"})
    assert response.status_code == 201
    assert response.json()["environment_refs"] == [PROD, VALIDATION]
    assert response.json()["revision"] == 2
    replay = client.post(endpoint, json=command(application).model_dump(mode="json"),
                         headers={"Idempotency-Key": "http-extension"})
    assert replay.status_code == 201 and replay.json() == response.json()
    malformed = command(application).model_dump(mode="json")
    malformed["payload"]["admission_state"] = "active"
    bad = client.post(endpoint, json=malformed, headers={"Idempotency-Key": "malformed"})
    assert bad.status_code == 422
    fresh = command(application).model_dump(mode="json")
    fresh["expected_revision"] = 0
    mismatch = client.post(endpoint, json=fresh, headers={"Idempotency-Key": "stale"})
    assert mismatch.status_code == 409
