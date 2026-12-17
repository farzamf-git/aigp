"""Exact allocated pair selection cannot create environment-wide HITL authority."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from agentic_harness.shared.identity import DecisionEffect
from apps.console.api.tests.test_allocated_application_authorization import (
    native_application as native_application,
)
from aigp_console_api.contracts import ReviewProjection, ScopeRef, utc_now
from aigp_console_api.onboarding.service import INDEX_SCOPE, binding_key
from aigp_console_api.onboarding_contracts import ScopeBindingIndex


@pytest.fixture
def hitl_pair(native_application):
    client, state, repo, binding, holder, reads = native_application
    holder[0] = replace(holder[0], actions=frozenset({"fleet:read"}),
                        action_scope_refs={"fleet:read": holder[0].scope_refs})
    for ref, scope in (("review:owned-app", binding.application_ref),
                       ("review:unbound-env", binding.environment),
                       ("review:foreign-app", "application:foreign")):
        state.reviews[ref] = ReviewProjection(review_ref=ref, scope_ref=scope, state="pending",
            task_type="release-exception", created_at=utc_now(),
            expires_at=utc_now() + timedelta(minutes=5), payload_ref="payload:" + ref)
    return client, state, repo, binding, holder, reads


def inventory(context, **changes):
    client, _, _, binding, _, _ = context
    params = {"application_ref": binding.application_ref, "environment": binding.environment, **changes}
    return client.get("/v1/operations/hitl", params=params)


def test_valid_selected_pair_reads_owned_reviews_without_environment_inheritance_or_mutation(hitl_pair):
    _, state, repo, binding, _, reads = hitl_pair
    before_scopes, before_records = dict(state.scopes), dict(repo.records)
    response = inventory(hitl_pair)
    assert response.status_code == 200, response.text
    assert [item["review"]["review_ref"] for item in response.json()] == ["review:owned-app"]
    assert response.json()[0]["can_decide"] is False
    assert binding.environment not in state.scopes
    assert state.scopes == before_scopes and repo.records == before_records
    assert reads == [("list", binding.scope_ref, "binding", 2),
                     ("get", INDEX_SCOPE, "binding-index", binding_key(binding.application_ref, binding.environment))]


def test_pair_selection_never_grants_standalone_environment_or_decision_access(hitl_pair, monkeypatch):
    client, state, _, binding, holder, _ = hitl_pair
    assert inventory(hitl_pair).status_code == 200
    only_environment = client.get("/v1/operations/hitl", params={"environment": binding.environment})
    assert only_environment.status_code == 403
    holder[0] = replace(holder[0], actions=holder[0].actions | {"hitl:decide"},
                        action_scope_refs={action: holder[0].scope_refs for action in ("fleet:read", "hitl:decide")})
    monkeypatch.setenv("AIGP_CONSOLE_HITL_RESOLVER", "test:unexecuted")
    before = dict(state.reviews)
    response = inventory(hitl_pair)
    assert [item["review"]["review_ref"] for item in response.json()] == ["review:owned-app"]
    # The existing canonical owned read can expose its legitimate decision
    # permission; a missing environment descriptor gains no such authority.
    denied = client.post("/v1/operations/hitl/review:unbound-env/decisions", json={
        "decision": "approve", "reason": "must remain denied", "expected_digest": "sha256:" + "0" * 64},
        headers={"Idempotency-Key": "offline-denied-env"})
    assert denied.status_code == 403
    assert state.reviews == before and not state.worker_documents


@pytest.mark.parametrize("coordinate", ["canonical", "composite", "environment"])
@pytest.mark.parametrize("other_action", [False, True])
def test_every_coordinate_requires_this_actions_explicit_grant(hitl_pair, coordinate, other_action):
    _, _, _, binding, holder, _ = hitl_pair
    denied = {"canonical": binding.application_ref, "composite": binding.scope_ref,
              "environment": binding.environment}[coordinate]
    if other_action:
        holder[0] = replace(holder[0], actions=frozenset({"fleet:read", "execute:read"}),
                            action_scope_refs={"fleet:read": holder[0].scope_refs - {denied},
                                               "execute:read": holder[0].scope_refs})
    else:
        holder[0] = replace(holder[0], scope_refs=holder[0].scope_refs - {denied},
                            action_scope_refs=None)
    assert inventory(hitl_pair).status_code == 403


@pytest.mark.parametrize("coordinate", ["canonical", "composite", "environment"])
def test_current_policy_denial_overrides_pair_ownership(hitl_pair, coordinate):
    _, _, _, binding, holder, _ = hitl_pair
    denied = {"canonical": binding.application_ref, "composite": binding.scope_ref,
              "environment": binding.environment}[coordinate]
    class Policy:
        def authorize(self, request):
            return SimpleNamespace(decision_id="decision:current",
                effect=DecisionEffect.DENY if request.resource_id == denied else DecisionEffect.ALLOW)
    holder[0] = replace(holder[0], policy_authorizer=Policy())
    assert inventory(hitl_pair).status_code == 403


@pytest.mark.parametrize("coordinate", ["canonical", "composite", "environment"])
def test_foreign_registered_metadata_is_never_overridden_by_pair(hitl_pair, coordinate):
    _, state, _, binding, _, _ = hitl_pair
    ref = {"canonical": binding.application_ref, "composite": binding.scope_ref,
           "environment": binding.environment}[coordinate]
    state.scopes[ref] = ScopeRef(scope_type="environment" if coordinate == "environment" else "application",
        safe_ref=ref, display_name="Foreign descriptor", security_domain_ref="security-domain:foreign")
    assert inventory(hitl_pair).status_code == 403


@pytest.mark.parametrize("change", [
    {"security_domain_ref": None}, {"security_domain_ref": "security-domain:foreign"},
    {"environment": "environment:foreign"}, {"application_ref": "application:foreign"},
])
def test_unowned_or_invalid_binding_denies_without_disclosing_metadata(hitl_pair, change):
    _, _, repo, binding, _, _ = hitl_pair
    # Invalid coordinate/metadata combinations are rejected by the stored-model
    # validator as well as by the exact ownership checks.
    repo.replace(binding.scope_ref, "binding", binding.ref, binding.model_copy(update=change), binding.revision)
    response = inventory(hitl_pair)
    assert response.status_code == 403
    assert "workspace_metadata" not in response.text and "application:foreign" not in response.text


@pytest.mark.parametrize("change", [
    {"binding_scope_ref": "application-environment:foreign"},
    {"environment_binding_ref": "environment-binding:foreign"},
    {"application_ref": "application:foreign"}, {"environment": "environment:foreign"},
])
def test_exact_owner_index_is_required(hitl_pair, change):
    _, _, repo, binding, _, _ = hitl_pair
    ref = binding_key(binding.application_ref, binding.environment)
    index = repo.get(INDEX_SCOPE, "binding-index", ref, ScopeBindingIndex)
    repo.replace(INDEX_SCOPE, "binding-index", ref, index.model_copy(update=change), index.revision)
    assert inventory(hitl_pair).status_code == 403


@pytest.mark.parametrize("absent", ["binding", "index", "ambiguous"])
def test_absent_or_ambiguous_pair_is_denied(hitl_pair, absent):
    _, _, repo, binding, _, _ = hitl_pair
    if absent == "ambiguous":
        extra = binding.model_copy(update={"ref": "environment-binding:ambiguous"})
        repo.insert(binding.scope_ref, "binding", extra.ref, extra)
    else:
        key = ((binding.scope_ref, "binding", binding.ref) if absent == "binding" else
               (INDEX_SCOPE, "binding-index", binding_key(binding.application_ref, binding.environment)))
        repo.records.pop(key)
    assert inventory(hitl_pair).status_code == 403


@pytest.mark.parametrize("wildcard", ["actions", "scopes"])
def test_wildcards_do_not_manufacture_pair_ownership(hitl_pair, wildcard):
    _, _, _, _, holder, reads = hitl_pair
    values = {"actions": frozenset({"*"})} if wildcard == "actions" else {"scope_refs": frozenset({"*"})}
    holder[0] = replace(holder[0], **values, action_scope_refs=None)
    assert inventory(hitl_pair).status_code == 403
    assert reads == []


def test_selected_environment_resolves_exact_index_when_application_has_multiple_bindings(hitl_pair):
    _, _, repo, binding, holder, reads = hitl_pair
    other = binding.model_copy(update={"ref": "environment-binding:second", "scope_ref": "application-environment:second",
        "environment": "environment:second", "workspace_metadata": binding.workspace_metadata.model_copy(update={
            "scope_ref": "application-environment:second", "environment": "environment:second"})})
    repo.insert(other.scope_ref, "binding", other.ref, other)
    original_ref = binding_key(binding.application_ref, binding.environment)
    ref = binding_key(binding.application_ref, other.environment)
    original = repo.get(INDEX_SCOPE, "binding-index", original_ref, ScopeBindingIndex)
    index = original.model_copy(update={"ref": ref, "environment": other.environment,
                                       "binding_scope_ref": other.scope_ref, "environment_binding_ref": other.ref})
    repo.insert(INDEX_SCOPE, "binding-index", ref, index)
    granted = holder[0].scope_refs | {other.scope_ref, other.environment}
    holder[0] = replace(holder[0], scope_refs=granted, action_scope_refs={"fleet:read": granted})
    reads.clear()
    response = inventory(hitl_pair, environment=other.environment)
    assert response.status_code == 200, response.text
    assert [item["review"]["review_ref"] for item in response.json()] == ["review:owned-app"]
    assert ("get", INDEX_SCOPE, "binding-index", ref) in reads
    assert ("get", INDEX_SCOPE, "binding-index", original_ref) not in reads
    assert all(row[1] in {binding.scope_ref, other.scope_ref, INDEX_SCOPE} for row in reads)


def test_pair_cache_is_request_local_and_revocation_denies_next_read(hitl_pair):
    _, _, repo, binding, _, _ = hitl_pair
    assert inventory(hitl_pair).status_code == 200
    repo.replace(binding.scope_ref, "binding", binding.ref,
                 binding.model_copy(update={"security_domain_ref": "security-domain:foreign"}), binding.revision)
    assert inventory(hitl_pair).status_code == 403


def test_unknown_environment_or_unbounded_grants_never_trigger_global_reads(hitl_pair):
    _, _, _, _, holder, reads = hitl_pair
    assert inventory(hitl_pair, environment="environment:ungranted").status_code == 403
    assert reads == []
    granted = holder[0].scope_refs | {f"application-environment:extra-{index}" for index in range(128)}
    holder[0] = replace(holder[0], scope_refs=granted, action_scope_refs={"fleet:read": granted})
    assert inventory(hitl_pair).status_code == 403
    assert reads == []
