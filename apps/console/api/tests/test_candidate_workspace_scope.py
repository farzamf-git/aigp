"""Build candidate inventory follows the selected authorized workspace."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import ReleaseCandidate, utc_now
from aigp_console_api.main import create_app
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState


@pytest.fixture
def workspace_candidates(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    original = state.systems["system:reference"]
    second = original.model_copy(update={
        "system_ref": "system:second", "application_ref": "application:second",
    })
    state.systems[second.system_ref] = second
    state.scopes[second.application_ref] = state.scopes[original.application_ref].model_copy(
        update={"safe_ref": second.application_ref, "display_name": "Second application"}
    )
    for label, system in (("reference", original), ("second", second)):
        candidate = ReleaseCandidate(
            candidate_ref=f"candidate:{label}", release_id=f"release:{label}",
            system_ref=system.system_ref, system_digest=system.digest,
            control_profile_ref=system.control_profile_ref,
            control_profile_digest=system.control_profile_digest,
            source_revision=f"commit:{label}", signature_ref="issuer:fixture",
            ci_profile_ref="ci:reference@1", state="certified", evidence_refs=(),
            created_at=utc_now(),
        )
        state.candidates[candidate.candidate_ref] = candidate
        state.candidate_systems[candidate.candidate_ref] = system
    principal = ConsolePrincipal(
        identity=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN, subject_key="actor:builder",
            identity_provider="local", security_domain_id="security-domain:reference",
        ),
        actions=frozenset({"build:read", "fleet:read"}),
        scope_refs=frozenset({"application:reference", "application:second"}),
        action_scope_refs={
            "build:read": frozenset({"application:reference", "application:second"}),
            "fleet:read": frozenset({"application:reference"}),
        },
    )
    holder = [principal]
    app = create_app(state)
    app.dependency_overrides[resolve_principal] = lambda: holder[0]
    return TestClient(app), state, holder


@pytest.mark.parametrize("application", ["reference", "second"])
def test_selected_workspace_filters_even_when_builder_can_read_both(
    workspace_candidates, application
):
    client, _state, _holder = workspace_candidates
    response = client.get("/v1/build/candidates",
                          params={"application_ref": f"application:{application}"})
    assert response.status_code == 200
    assert [item["candidate_ref"] for item in response.json()] == [f"candidate:{application}"]


@pytest.mark.parametrize("mutation", ["move", "delete"])
def test_workspace_filter_uses_certified_snapshot_after_system_changes(
    workspace_candidates, mutation
):
    client, state, _holder = workspace_candidates
    if mutation == "move":
        state.systems["system:reference"] = state.systems["system:reference"].model_copy(
            update={"application_ref": "application:second"}
        )
    else:
        del state.systems["system:reference"]
    response = client.get("/v1/build/candidates",
                          params={"application_ref": "application:reference"})
    assert response.status_code == 200
    assert [item["candidate_ref"] for item in response.json()] == ["candidate:reference"]


def test_unfiltered_inventory_keeps_all_authorized_workspaces(workspace_candidates):
    client, _state, _holder = workspace_candidates
    response = client.get("/v1/build/candidates")
    assert response.status_code == 200
    assert {item["candidate_ref"] for item in response.json()} == {
        "candidate:reference", "candidate:second",
    }


@pytest.mark.parametrize("application", ["second", "unassigned", "unknown"])
def test_explicit_workspace_requires_the_build_action_scope_pair(
    workspace_candidates, application
):
    client, _state, holder = workspace_candidates
    # A grant to another action must not authorize this Build inventory query.
    holder[0] = replace(holder[0], action_scope_refs={
        "build:read": frozenset({"application:reference"}),
        "fleet:read": frozenset({"application:second", "application:unassigned"}),
    })
    response = client.get("/v1/build/candidates",
                          params={"application_ref": f"application:{application}"})
    assert response.status_code == 403
    default = client.get("/v1/build/candidates")
    assert default.status_code == 200
    assert [item["candidate_ref"] for item in default.json()] == ["candidate:reference"]


@pytest.mark.parametrize("scope_case", ["missing", "other-security-domain"])
def test_hosted_workspace_query_requires_a_registered_same_domain_scope(
    workspace_candidates, monkeypatch, scope_case
):
    client, state, holder = workspace_candidates
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "jwt")
    if scope_case == "missing":
        del state.scopes["application:second"]
    else:
        state.scopes["application:second"] = state.scopes["application:second"].model_copy(
            update={"security_domain_ref": "security-domain:other"}
        )
    # The action grant exists, so the catalog/domain fence must reject the query.
    assert "application:second" in holder[0].action_scope_refs["build:read"]
    response = client.get("/v1/build/candidates",
                          params={"application_ref": "application:second"})
    assert response.status_code == 403


@pytest.mark.parametrize("selected_scope", ["environment:reference", "application:missing"])
def test_granted_scope_must_be_a_registered_application(
    workspace_candidates, selected_scope
):
    client, state, holder = workspace_candidates
    holder[0] = replace(holder[0], scope_refs=holder[0].scope_refs | {selected_scope},
                        action_scope_refs={
                            **holder[0].action_scope_refs,
                            "build:read": holder[0].action_scope_refs["build:read"] | {selected_scope},
                        })
    if selected_scope.startswith("environment:"):
        assert state.scopes[selected_scope].scope_type == "environment"
    else:
        assert selected_scope not in state.scopes
    response = client.get("/v1/build/candidates",
                          params={"application_ref": selected_scope})
    assert response.status_code == 403
