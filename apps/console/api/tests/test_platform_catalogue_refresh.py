"""Reviewed catalogue transitions only; controlled datastore, no provider proof."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.console.api.tests.test_onboarding_lifecycle import second_approver
from apps.console.api.tests.test_platform_registration import (
    approved_operation,
    config,
    envelope,
    fixture,
    principal,
)
from aigp_console_api.onboarding.executor import TARGET_SCOPE, OnboardingExecutor
from aigp_console_api.onboarding.platform import (
    ENTRY_KIND,
    REFRESH_HISTORY,
    REFRESH_KIND,
    REFRESH_READ_SET,
    CatalogueRefreshHistory,
    PlatformConfiguration,
    PlatformRegistrationComposition,
    RegisteredService,
    RegistrationInputPayload,
    RegistrationPayload,
    entry_ref,
)
from aigp_console_api.onboarding.routes import register_onboarding_routes
from aigp_console_api.onboarding_contracts import (
    ApplyPayload,
    ApprovalPayload,
    EnvironmentBinding,
    ExecutionGrantRef,
    OnboardingOperation,
    PlanCreatePayload,
    ServiceProjection,
    TargetFence,
    canonical_bytes,
    changed,
)


def prepare_plan(service, user, composition, binding, *, key="refresh"):
    source = composition.prepare(binding, user, key + "-input", envelope(
        RegistrationInputPayload, {"service_refs": [
            value.service_ref for value in composition.configuration.profiles[0].services]}))
    return service.create_plan(binding, user, key + "-plan", envelope(
        PlanCreatePayload, {"purpose": "bootstrap", "subject": source.subject.model_dump(mode="json")}))


def approve_apply(service, user, binding, result, *, key="refresh"):
    plan, status = result["plan"], result["status"]
    decision = service.approve(binding, plan.ref, second_approver(user), key + "-approve", envelope(ApprovalPayload, {
        "plan_digest": plan.plan_digest, "decision": "approve", "reason_code": "reviewed-catalogue-refresh",
    }, revision=status.revision, subject=status.ref))
    status = decision["status"]
    return service.apply(binding, plan.ref, user, key + "-apply", envelope(ApplyPayload, {
        "plan_digest": plan.plan_digest, "approval_ref": status.approval_ref,
    }, revision=status.revision, subject=status.ref))


def registered_fixture(*, six=False):
    service, repo, user, composition, current, bindings = fixture()
    binding = bindings[0]
    if six:
        value = config().model_dump(mode="json")
        existing = value["profiles"][0]["services"][0]
        value["profiles"][0]["services"] = [
            {**existing, "service_ref": f"service:{index}", "display_name": f"Service {index}"}
            for index in range(6)]
        composition = PlatformRegistrationComposition(
            service, PlatformConfiguration.model_validate(value),
            principal_resolver=lambda _identity: current["user"])
        accepted = approve_apply(service, user, binding,
            prepare_plan(service, user, composition, binding, key="initial"), key="initial")
    else:
        accepted = approved_operation(service, user, composition, binding)
    assert OnboardingExecutor(service).run(binding.scope_ref, accepted.ref).state == "succeeded"
    old_configuration = composition.configuration
    values = old_configuration.model_dump(mode="json")
    # A full registration-profile change affects all entries' authority digest,
    # even when only one service's own configuration changed.
    values["profiles"][0]["services"][0]["configuration_digest"] = "sha256:" + "2" * 64
    composition = PlatformRegistrationComposition(
        service, PlatformConfiguration.model_validate(values),
        principal_resolver=lambda _identity: current["user"])
    return service, repo, user, composition, current, binding, old_configuration


@pytest.mark.parametrize("six", [False, True])
def test_reviewed_profile_refresh_preserves_history_and_never_admits_traffic(six):
    service, repo, user, composition, _current, binding, _old = registered_fixture(six=six)
    before_binding = service.summary(binding)
    entries = repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService)
    old_records = {key: value for key, value in repo.records.items()
                   if key[0] == binding.scope_ref and key[1] in {"effect", "verification", "plan", "operation"}}
    result = prepare_plan(service, user, composition, binding)
    assert len(result["plan"].effects) == (6 if six else 2)
    assert all(effect.payload.kind == REFRESH_KIND for effect in result["plan"].effects)
    # Preparing and reviewing do not write registered entries.
    assert repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService) == entries
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []
    accepted = approve_apply(service, user, binding, result)
    assert OnboardingExecutor(service).run(binding.scope_ref, accepted.ref).state == "succeeded"
    histories = repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory)
    assert len(histories) == len(entries)
    assert {value.prior_entry.ref: value.prior_entry for value in histories} == {
        value.ref: value for value in entries}
    for history in histories:
        assert history.updated_entry.revision == history.prior_entry.revision + 1
        assert history.updated_projection.state == (
            "configured" if history.updated_entry.service.provider_binding_ref else "unavailable")
        assert history.updated_projection.observation_ref is None
        assert history.operation_ref == accepted.ref
        assert history.coverage == "platform-catalogue-registration-only"
    assert all(repo.records[key] == value for key, value in old_records.items())
    assert service.summary(binding) == before_binding
    assert not before_binding["ordinary_traffic_verified"]
    assert before_binding["admission"].state == "quarantined"
    effects = service.operation_projection(binding, accepted.ref)["effects"]
    assert all(value.state == "verified" for value in effects)


@pytest.mark.parametrize("field,value", [
    ("owner", "identity"), ("provider_binding_ref", "binding:foreign"),
    ("provider", "another-provider"), ("location_ref", "location:foreign"),
])
def test_refresh_rejects_changed_native_or_owner_identity(field, value):
    service, repo, user, composition, current, binding, _old = registered_fixture()
    config_values = composition.configuration.model_dump(mode="json")
    config_values["profiles"][0]["services"][0][field] = value
    composition = PlatformRegistrationComposition(service, PlatformConfiguration.model_validate(config_values),
        principal_resolver=lambda _identity: current["user"])
    before = deepcopy(repo.records)
    with pytest.raises(HTTPException) as error:
        prepare_plan(service, user, composition, binding)
    assert error.value.detail["code"] == "catalogue_refresh_identity_changed"
    assert {key: value for key, value in repo.records.items() if key[1] == ENTRY_KIND} == {
        key: value for key, value in before.items() if key[1] == ENTRY_KIND}


def test_refresh_rejects_source_policy_or_allocated_application_alias_changes():
    service, _repo, user, composition, current, binding, _old = registered_fixture()
    values = composition.configuration.model_dump(mode="json")
    values["profiles"][0]["allocation_policy"]["source_policy_ref"] = "source-policy:foreign"
    composition = PlatformRegistrationComposition(service, PlatformConfiguration.model_validate(values),
        principal_resolver=lambda _identity: current["user"])
    with pytest.raises(HTTPException) as error:
        prepare_plan(service, user, composition, binding)
    assert error.value.detail["code"] == "registration_profile_changed"


@pytest.mark.parametrize("kind,model", [(ENTRY_KIND, RegisteredService), ("service", ServiceProjection)])
def test_current_entry_or_projection_drift_invalidates_review_before_approval(kind, model):
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    ref = entry_ref("service:shared-registry")
    before = repo.get(binding.scope_ref, kind, ref, model)
    repo.replace(binding.scope_ref, kind, ref, changed(before, "actor:other"), before.revision)
    with pytest.raises(HTTPException) as error:
        approve_apply(service, user, binding, result)
    assert error.value.detail["code"] == "read_set_conflict"
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []


def test_atomic_cas_rejects_concurrent_change_between_dispatch_and_refresh_write(monkeypatch):
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    transaction = repo.transaction
    raced = False

    def racing_transaction(writes):
        nonlocal raced
        if not raced and any(value.kind == REFRESH_HISTORY for value in writes):
            raced = True
            entry_write = next(value for value in writes if value.kind == ENTRY_KIND)
            before = repo.get(binding.scope_ref, ENTRY_KIND, entry_write.ref, RegisteredService)
            repo.replace(binding.scope_ref, ENTRY_KIND, before.ref,
                         changed(before, "actor:concurrent"), before.revision)
        return transaction(writes)

    monkeypatch.setattr(repo, "transaction", racing_transaction)
    result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    assert result.state == "reconciliation_required"
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []
    assert all(row.revision == 1 for row in repo.list(binding.scope_ref, "service", ServiceProjection))


def test_exact_self_transition_survives_worker_continuation_without_replaying_first_effect(monkeypatch):
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    executor = OnboardingExecutor(service)
    observe = executor._observe

    def crash_after_verified(*args):
        observe(*args)
        raise RuntimeError("Controlled worker interruption after durable verification")

    monkeypatch.setattr(executor, "_observe", crash_after_verified)
    with pytest.raises(RuntimeError):
        executor.run(binding.scope_ref, operation.ref)
    first = repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory)
    assert len(first) == 1
    current = repo.get(binding.scope_ref, "operation", operation.ref, OnboardingOperation)
    assert current.state == "running"
    completed = OnboardingExecutor(service).continue_approved(
        binding.scope_ref, operation.ref, expected_revision=current.revision)
    assert completed.state == "succeeded"
    assert repo.get(binding.scope_ref, REFRESH_HISTORY, first[0].ref, CatalogueRefreshHistory) == first[0]
    assert len(repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory)) == 2


def test_self_transition_is_not_a_general_stale_plan_or_foreign_operation_exception():
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    assert OnboardingExecutor(service).run(binding.scope_ref, operation.ref).state == "succeeded"
    with pytest.raises(HTTPException) as error:
        service.check_plan(result["plan"], binding)
    assert error.value.detail["code"] == "read_set_conflict"
    with pytest.raises(HTTPException):
        service.check_plan(result["plan"], binding, current_operation_ref="operation:foreign")
    history = repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory)[0]
    repo.replace(binding.scope_ref, ENTRY_KIND, history.updated_entry.ref,
                 changed(history.updated_entry, "actor:foreign"), history.updated_entry.revision)
    with pytest.raises(HTTPException):
        service.check_plan(result["plan"], binding, current_operation_ref=operation.ref)


def test_independent_readback_rejects_missing_or_foreign_history(monkeypatch):
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    original = composition.refresh_adapter.read_back

    def missing_history(context):
        payload = composition.refresh_adapter._refresh(context)
        from aigp_console_api.onboarding.platform import refresh_history_ref
        history = repo.get(binding.scope_ref, REFRESH_HISTORY, refresh_history_ref(payload), CatalogueRefreshHistory)
        repo.replace(binding.scope_ref, REFRESH_HISTORY, history.ref,
                     changed(history, "actor:foreign", operation_ref="operation:foreign"), history.revision)
        return original(context)

    monkeypatch.setattr(composition.refresh_adapter, "read_back", missing_history)
    result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    assert result.state == "reconciliation_required"
    assert not service.summary(binding)["ordinary_traffic_verified"]


def test_refresh_readset_never_overrides_the_environment_binding_fence():
    service, _repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    subject = next(value for value in result["plan"].read_set if value.subject_kind == "environment-binding")
    service.read_set_transition_resolver = lambda *_args: SimpleNamespace(revision=binding.revision + 1)
    with pytest.raises(HTTPException):
        service.assert_read_set(binding, (subject.model_copy(update={
            "logical_revision": binding.revision + 1}),), current_operation_ref="operation:foreign")


def test_refresh_history_route_is_scoped_read_only_and_requires_registry_permission():
    service, _repo, user, composition, _current, binding, _old = registered_fixture()
    operation = approve_apply(service, user, binding, prepare_plan(service, user, composition, binding))
    assert OnboardingExecutor(service).run(binding.scope_ref, operation.ref).state == "succeeded"
    app = FastAPI()
    register_onboarding_routes(app, service)
    from aigp_console_api.auth import resolve_principal
    app.dependency_overrides[resolve_principal] = lambda: user
    client = TestClient(app)
    path = f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}/registered-service-history"
    response = client.get(path + "?limit=1")
    assert response.status_code == 200 and len(response.json()["items"]) == 1
    assert response.json()["next_cursor"]
    app.dependency_overrides[resolve_principal] = lambda: principal(actions="onboarding:read")
    assert client.get(path).status_code == 403


def test_legacy_registration_wire_retains_exact_fields_and_new_kind_is_separate():
    service, _repo, user, composition, _current, bindings = fixture()
    result = prepare_plan(service, user, composition, bindings[0], key="legacy")
    assert all(value.payload.kind == "platform-catalogue-registration" for value in result["plan"].effects)
    assert not any(value.subject_kind == REFRESH_READ_SET for value in result["plan"].read_set)
    effect = result["plan"].effects[0]
    from aigp_console_api.onboarding.canonical import parse_finite_json
    payload = parse_finite_json(service.repository.get_artifact(
        bindings[0].scope_ref, effect.payload.input_artifact))
    assert set(payload) == {"application_ref", "environment", "scope_ref", "service", "configuration_digest"}
    assert RegistrationPayload.model_validate(payload).model_dump(mode="json") == payload


def test_current_actor_revocation_and_approved_profile_change_prevent_queued_refresh():
    service, repo, user, composition, current, binding, _old = registered_fixture()
    operation = approve_apply(service, user, binding, prepare_plan(service, user, composition, binding))
    prior = repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService)
    current["user"] = principal(actions="onboarding:read,registry:read")
    result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    assert result.state == "failed" and result.failure_code == "current_authority_denied"
    assert repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService) == prior
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []


def test_a_new_profile_after_approval_cannot_refresh_using_an_old_grant():
    service, repo, user, composition, current, binding, _old = registered_fixture()
    operation = approve_apply(service, user, binding, prepare_plan(service, user, composition, binding))
    values = composition.configuration.model_dump(mode="json")
    values["profiles"][0]["source_revision"] = "3" * 40
    PlatformRegistrationComposition(service, PlatformConfiguration.model_validate(values),
        principal_resolver=lambda _identity: current["user"])
    with pytest.raises(HTTPException) as error:
        OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    assert error.value.status_code == 403
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []


def test_catalogue_refresh_cannot_carry_forward_native_health_observation():
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    ref = entry_ref("service:shared-registry")
    before = repo.get(binding.scope_ref, "service", ref, ServiceProjection)
    repo.replace(binding.scope_ref, "service", ref,
                 changed(before, "observer:controlled", state="verified",
                         observation_ref="observation:controlled-native"), before.revision)
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    assert OnboardingExecutor(service).run(binding.scope_ref, operation.ref).state == "succeeded"
    history = next(value for value in repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory)
                   if value.prior_projection.ref == ref)
    assert history.prior_projection.state == "verified"
    assert history.prior_projection.observation_ref == "observation:controlled-native"
    assert history.updated_projection.state == "configured"
    assert history.updated_projection.observation_ref is None


@pytest.mark.parametrize("field,value", [
    ("scope_ref", "application-environment:foreign"),
    ("effect_ref", "effect:foreign"),
    ("updated_by_ref", "actor:foreign"),
])
def test_foreign_history_headers_cannot_resolve_a_stale_readset(field, value):
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    assert OnboardingExecutor(service).run(binding.scope_ref, operation.ref).state == "succeeded"
    history = repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory)[0]
    # Controlled corruption probe: stored revision changes, so even a matching
    # domain content is never treated as the immutable self-authored transition.
    corrupted = changed(history, "actor:foreign", **{field: value})
    if field == "scope_ref":
        # Simulate corrupt stored bytes outside the registered write API; normal
        # repository writes already reject a header/partition scope mismatch.
        repo.records[(binding.scope_ref, REFRESH_HISTORY, history.ref)] = canonical_bytes(corrupted)
    else:
        repo.replace(binding.scope_ref, REFRESH_HISTORY, history.ref, corrupted, history.revision)
    with pytest.raises(HTTPException) as error:
        service.check_plan(result["plan"], binding, current_operation_ref=operation.ref)
    assert error.value.detail["code"] == "read_set_conflict"


def test_refresh_inventory_and_prepare_replay_do_not_rewrite_owned_entries():
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    before = repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService)
    first = prepare_plan(service, user, composition, binding)
    second = prepare_plan(service, user, composition, binding)
    assert first == second
    assert repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService) == before
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []


def test_a_different_plan_cannot_borrow_an_exact_self_transition_from_another_operation():
    service, _repo, user, composition, _current, binding, _old = registered_fixture()
    original = prepare_plan(service, user, composition, binding, key="first-review")
    other = prepare_plan(service, user, composition, binding, key="other-review")
    assert original["plan"].ref != other["plan"].ref
    assert original["plan"].read_set[0].subject_ref == other["plan"].read_set[0].subject_ref
    operation = approve_apply(service, user, binding, original)
    assert OnboardingExecutor(service).run(binding.scope_ref, operation.ref).state == "succeeded"
    service.check_plan(original["plan"], binding, current_operation_ref=operation.ref)
    with pytest.raises(HTTPException) as error:
        service.check_plan(other["plan"], binding, current_operation_ref=operation.ref)
    assert error.value.detail["code"] == "read_set_conflict"


@pytest.mark.parametrize("kind,model", [
    ("grant", ExecutionGrantRef), ("operation", OnboardingOperation),
    ("binding", EnvironmentBinding), ("target", TargetFence),
])
def test_refresh_cas_includes_live_authority_and_lease_checks(kind, model, monkeypatch):
    service, repo, user, composition, _current, binding, _old = registered_fixture()
    result = prepare_plan(service, user, composition, binding)
    operation = approve_apply(service, user, binding, result)
    entries = repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService)
    projections = repo.list(binding.scope_ref, "service", ServiceProjection)
    transaction = repo.transaction
    raced = False

    def revoke_between_authorization_and_cas(writes):
        nonlocal raced
        if not raced and any(value.kind == REFRESH_HISTORY for value in writes):
            raced = True
            check = next(value for value in writes if value.kind == kind)
            current = repo.get(check.scope_ref, kind, check.ref, model)
            updates = {"revocation_status": "revoked"} if kind == "grant" else {}
            if kind == "operation":
                updates = {"state": "cancelled"}
            if kind == "target":
                updates = {"operation_ref": "operation:foreign", "effect_ref": "effect:foreign"}
                assert check.scope_ref == TARGET_SCOPE
            repo.replace(check.scope_ref, kind, check.ref,
                         changed(current, "actor:concurrent", **updates), current.revision)
        return transaction(writes)

    monkeypatch.setattr(repo, "transaction", revoke_between_authorization_and_cas)
    try:
        completed = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
        assert completed.state != "succeeded"
    except HTTPException as error:
        # A concurrent operation cancellation also rejects the executor's
        # subsequent observation CAS; the original cancellation is preserved.
        assert error.status_code == 409
    assert raced
    assert repo.list(binding.scope_ref, ENTRY_KIND, RegisteredService) == entries
    assert repo.list(binding.scope_ref, "service", ServiceProjection) == projections
    assert repo.list(binding.scope_ref, REFRESH_HISTORY, CatalogueRefreshHistory) == []
