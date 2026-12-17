"""Canonical application reads require exact persisted, scoped ownership."""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import DecisionEffect
from apps.console.api.tests.test_onboarding_lifecycle import fixture_service, principal
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import resolve_principal
from aigp_console_api.contracts import ScopeRef
from aigp_console_api.onboarding import service as service_module
from aigp_console_api.onboarding.service import INDEX_SCOPE, binding_key
from aigp_console_api.onboarding_contracts import ScopeBindingIndex
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState


@pytest.fixture
def native_application(monkeypatch):
    for name in ("AIGP_CONSOLE_FINOPS_FACTORY", "AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY",
                 "AIGP_CONSOLE_IDENTITY_DIRECTORY_ENABLED", "AIGP_CONSOLE_IDENTITY_DIRECTORY_FACTORY",
                 "AIGP_CONSOLE_ADOPTION_FACTORY", "AIGP_CONSOLE_ONBOARDING_FACTORY",
                 "AIGP_CONSOLE_ASSISTANT_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "api_gateway")
    service, repo, _, binding = fixture_service()
    monkeypatch.setattr(service_module, "service_from_environment", lambda _: service)
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    from aigp_console_api.main import create_app
    app = create_app(state)
    holder = [principal(actions="control:read",
                        scopes=",".join((binding.application_ref, binding.scope_ref, binding.environment)))]
    holder[0] = replace(holder[0], action_scope_refs={"control:read": holder[0].scope_refs})
    app.dependency_overrides[resolve_principal] = lambda: holder[0]
    reads = []
    original_list, original_get = repo.list, repo.get

    def scoped_list(scope, kind, model, *, limit=100):
        reads.append(("list", scope, kind, limit))
        return original_list(scope, kind, model, limit=limit)

    def exact_get(scope, kind, ref, model):
        reads.append(("get", scope, kind, ref))
        return original_get(scope, kind, ref, model)

    monkeypatch.setattr(repo, "list", scoped_list)
    monkeypatch.setattr(repo, "get", exact_get)
    return TestClient(app), state, repo, binding, holder, reads


def read_configuration(context, application_ref=None):
    client, _, _, binding, _, _ = context
    return client.get("/v1/control/configurations",
                      params={"application_ref": application_ref or binding.application_ref})


def test_allocated_canonical_control_read_uses_current_owned_binding_without_state_mutation(native_application):
    _, state, repo, binding, _, reads = native_application
    scopes, stored = dict(state.scopes), dict(repo.records)
    response = read_configuration(native_application)
    assert response.status_code == 200, response.text
    assert response.json()["application_ref"] == binding.application_ref
    assert len(response.json()["entries"]) == 29
    assert response.json()["identity"]["provider_kind"] == "generic_oidc"
    assert state.scopes == scopes and repo.records == stored
    # The directory check reuses this request's scoped ownership read. No
    # global scan, canonical alias partition read or synthetic registration.
    assert reads == [
        ("list", binding.scope_ref, "binding", 2),
        ("get", INDEX_SCOPE, "binding-index", binding_key(binding.application_ref, binding.environment)),
    ]


def test_canonical_governance_read_uses_the_same_exact_owned_authority(native_application):
    client, _, _, binding, holder, _ = native_application
    holder[0] = replace(holder[0], actions=frozenset({"governance:read"}),
                        action_scope_refs={"governance:read": holder[0].scope_refs})
    response = client.get("/v1/enterprise/governance",
                          params={"application_ref": binding.application_ref})
    assert response.status_code == 200, response.text
    assert response.json()["application_ref"] == binding.application_ref


@pytest.mark.parametrize("missing", ["canonical", "composite", "environment"])
def test_every_coordinate_needs_explicit_scope_and_action_grants(native_application, missing):
    _, _, _, binding, holder, _ = native_application
    ref = {"canonical": binding.application_ref, "composite": binding.scope_ref,
           "environment": binding.environment}[missing]
    holder[0] = replace(holder[0], scope_refs=holder[0].scope_refs - {ref})
    assert read_configuration(native_application).status_code == 403


@pytest.mark.parametrize("missing", ["canonical", "composite", "environment"])
def test_another_actions_coordinate_grants_do_not_elevate_control_read(native_application, missing):
    _, _, _, binding, holder, _ = native_application
    ref = {"canonical": binding.application_ref, "composite": binding.scope_ref,
           "environment": binding.environment}[missing]
    holder[0] = replace(holder[0], actions=frozenset({"control:read", "governance:read"}),
                        action_scope_refs={
                            "control:read": holder[0].scope_refs - {ref},
                            "governance:read": holder[0].scope_refs,
                        })
    assert read_configuration(native_application).status_code == 403


@pytest.mark.parametrize("wildcard", ["actions", "scopes"])
def test_native_wildcards_do_not_manufacture_missing_application_ownership(native_application, wildcard):
    _, _, _, _, holder, _ = native_application
    updates = {"actions": frozenset({"*"})} if wildcard == "actions" else {"scope_refs": frozenset({"*"})}
    holder[0] = replace(holder[0], **updates, action_scope_refs=None)
    assert read_configuration(native_application).status_code == 403


@pytest.mark.parametrize("change", [
    {"application_ref": "application:other"},
    {"environment": "environment:other"},
    {"security_domain_ref": "security-domain:other"},
    {"security_domain_ref": None},
])
def test_foreign_or_unowned_binding_never_authorizes_canonical_control(native_application, change):
    _, _, repo, binding, _, _ = native_application
    updates = dict(change)
    metadata_changes = {key: value for key, value in change.items() if key in {"application_ref", "environment"}}
    if metadata_changes:
        updates["workspace_metadata"] = binding.workspace_metadata.model_copy(update=metadata_changes)
    repo.replace(binding.scope_ref, "binding", binding.ref, binding.model_copy(update=updates), binding.revision)
    response = read_configuration(native_application)
    assert response.status_code == 403
    assert "entries" not in response.json()


def test_invalid_stored_binding_metadata_denies_without_validation_payload_leak(native_application):
    _, _, repo, binding, _, _ = native_application
    repo.replace(binding.scope_ref, "binding", binding.ref, binding.model_copy(
        update={"application_ref": "application:confidential-foreign"}), binding.revision)
    response = read_configuration(native_application)
    assert response.status_code == 403
    assert "confidential-foreign" not in response.text and "workspace_metadata" not in response.text


def test_cross_security_domain_is_denied_before_binding_disclosure(native_application):
    _, _, _, _, holder, _ = native_application
    holder[0] = replace(holder[0], identity=holder[0].identity.model_copy(
        update={"security_domain_id": "security-domain:foreign"}))
    assert read_configuration(native_application).status_code == 403


@pytest.mark.parametrize("coordinate", ["canonical", "composite", "environment"])
def test_current_policy_denial_overrides_explicit_coordinate_grants(native_application, coordinate):
    _, _, _, binding, holder, _ = native_application
    denied_ref = {"canonical": binding.application_ref, "composite": binding.scope_ref,
                  "environment": binding.environment}[coordinate]

    class ScopedPolicy:
        def authorize(self, request):
            return SimpleNamespace(decision_id="decision:current",
                effect=DecisionEffect.DENY if request.resource_id == denied_ref else DecisionEffect.ALLOW)

    holder[0] = replace(holder[0], policy_authorizer=ScopedPolicy())
    assert read_configuration(native_application).status_code == 403


def test_two_applications_cannot_share_canonical_authority_through_one_owned_partition(native_application):
    _, _, repo, binding, holder, _ = native_application
    other = binding.model_copy(update={
        "ref": "environment-binding:second", "scope_ref": "application-environment:second",
        "application_ref": "application:second", "environment": "environment:second",
        "workspace_metadata": binding.workspace_metadata.model_copy(update={
            "scope_ref": "application-environment:second", "application_ref": "application:second",
            "environment": "environment:second"}),
    })
    repo.insert(other.scope_ref, "binding", other.ref, other)
    ref = binding_key(other.application_ref, other.environment)
    original_ref = binding_key(binding.application_ref, binding.environment)
    index = repo.get(INDEX_SCOPE, "binding-index", original_ref, ScopeBindingIndex).model_copy(update={
        "ref": ref, "application_ref": other.application_ref, "environment": other.environment,
        "binding_scope_ref": other.scope_ref, "environment_binding_ref": other.ref,
    })
    repo.insert(INDEX_SCOPE, "binding-index", ref, index)
    granted = frozenset({binding.application_ref, other.scope_ref, other.environment})
    holder[0] = replace(holder[0], scope_refs=granted, action_scope_refs={"control:read": granted})
    assert read_configuration(native_application).status_code == 403
    granted |= {other.application_ref}
    holder[0] = replace(holder[0], scope_refs=granted, action_scope_refs={"control:read": granted})
    assert read_configuration(native_application, other.application_ref).status_code == 200
    assert read_configuration(native_application).status_code == 403
    assert repo.get(binding.scope_ref, "binding", binding.ref, type(binding)) == binding


def test_existing_foreign_canonical_scope_is_not_overridden_by_allocated_binding(native_application):
    _, state, _, binding, _, reads = native_application
    state.scopes[binding.application_ref] = ScopeRef(scope_type="application", safe_ref=binding.application_ref,
        display_name="Foreign canonical application", security_domain_ref="security-domain:foreign")
    assert read_configuration(native_application).status_code == 403
    assert reads == []


def test_existing_foreign_composite_metadata_is_not_overridden(native_application):
    _, state, _, binding, _, _ = native_application
    state.scopes[binding.scope_ref] = ScopeRef(scope_type="application", safe_ref=binding.scope_ref,
        display_name="Foreign partition", security_domain_ref="security-domain:foreign")
    assert read_configuration(native_application).status_code == 403


@pytest.mark.parametrize("change", [
    {"binding_scope_ref": "application-environment:foreign"},
    {"environment_binding_ref": "environment-binding:foreign"},
    {"application_ref": "application:foreign"},
    {"environment": "environment:foreign"},
])
def test_ownership_index_must_match_all_exact_binding_coordinates(native_application, change):
    _, _, repo, binding, _, _ = native_application
    ref = binding_key(binding.application_ref, binding.environment)
    index = repo.get(INDEX_SCOPE, "binding-index", ref, ScopeBindingIndex)
    repo.replace(INDEX_SCOPE, "binding-index", ref, index.model_copy(update=change), index.revision)
    assert read_configuration(native_application).status_code == 403


@pytest.mark.parametrize("absent", ["binding", "index"])
def test_missing_ownership_records_are_denied_without_alias_fallback(native_application, absent):
    _, _, repo, binding, _, _ = native_application
    key = ((binding.scope_ref, "binding", binding.ref) if absent == "binding"
           else (INDEX_SCOPE, "binding-index", binding_key(binding.application_ref, binding.environment)))
    repo.records.pop(key)
    assert read_configuration(native_application).status_code == 403


def test_ambiguous_partition_is_denied(native_application):
    _, _, repo, binding, _, _ = native_application
    extra = binding.model_copy(update={"ref": "environment-binding:another"})
    repo.insert(binding.scope_ref, "binding", extra.ref, extra)
    assert read_configuration(native_application).status_code == 403


def test_request_cache_does_not_survive_revoked_or_changed_ownership(native_application):
    _, _, repo, binding, _, reads = native_application
    assert read_configuration(native_application).status_code == 200
    repo.replace(binding.scope_ref, "binding", binding.ref,
                 binding.model_copy(update={"security_domain_ref": "security-domain:foreign"}), binding.revision)
    assert read_configuration(native_application).status_code == 403
    assert sum(item[:3] == ("list", binding.scope_ref, "binding") for item in reads) == 2


def test_canonical_alias_and_unbounded_partition_inventory_never_trigger_global_reads(native_application):
    _, _, _, binding, holder, reads = native_application
    holder[0] = replace(holder[0], scope_refs=holder[0].scope_refs | {"application:foreign"},
                        action_scope_refs=None)
    assert read_configuration(native_application, "application:foreign").status_code == 403
    reads.clear()
    holder[0] = replace(holder[0], scope_refs=holder[0].scope_refs | {
        f"application-environment:explicit-{index}" for index in range(128)})
    assert read_configuration(native_application, binding.application_ref).status_code == 403
    assert reads == []


def test_governance_only_read_does_not_gain_identity_directory_disclosure(native_application):
    _, _, _, _, holder, _ = native_application
    holder[0] = replace(holder[0], actions=frozenset({"governance:read"}),
                        action_scope_refs={"governance:read": holder[0].scope_refs})
    response = read_configuration(native_application)
    assert response.status_code == 200
    assert response.json()["identity"]["provider_kind"] == "restricted"
    assert response.json()["identity"]["groups"] == []


def test_registered_legacy_application_does_not_require_new_binding_records(native_application):
    client, state, _, _, holder, reads = native_application
    holder[0] = replace(holder[0], identity=holder[0].identity.model_copy(
        update={"security_domain_id": state.scopes["application:reference"].security_domain_ref}),
        scope_refs=frozenset({"application:reference"}),
        action_scope_refs={"control:read": frozenset({"application:reference"})})
    response = client.get("/v1/control/configurations", params={"application_ref": "application:reference"})
    assert response.status_code == 200, response.text
    assert reads == []
