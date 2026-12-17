"""Transport authorization and helper disclosure for real scoped owner records."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from apps.console.api.tests.test_onboarding_lifecycle import (
    allocation,
    fixture_service,
    principal,
)
from aigp_console_api import assistant
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import resolve_principal
from aigp_console_api.contracts import utc_now
from aigp_console_api.onboarding import service as service_module
from aigp_console_api.onboarding.observation_contracts import RuntimeInfrastructureEvidence
from aigp_console_api.onboarding.platform import ApprovedService, RegisteredService
from aigp_console_api.onboarding.service import header
from aigp_console_api.operations_contracts import ResourceInstance
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState

APP = "application:reference"
ENV = "environment:reference"


@pytest.fixture
def native_http(monkeypatch):
    for name in ("AIGP_CONSOLE_FINOPS_FACTORY", "AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY",
                 "AIGP_CONSOLE_IDENTITY_DIRECTORY_ENABLED", "AIGP_CONSOLE_IDENTITY_DIRECTORY_FACTORY",
                 "AIGP_CONSOLE_ADOPTION_FACTORY", "AIGP_CONSOLE_ONBOARDING_FACTORY",
                 "AIGP_CONSOLE_ASSISTANT_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "api_gateway")
    service, repo, _, binding = fixture_service()
    other_policy = service.policies[0].model_copy(update={
        "policy_ref": "policy:other", "application_ref": "application:other",
        "scope_ref": "application-environment:other", "environment": "environment:other"})
    service.policies += (other_policy,)
    other_command = allocation()
    other_command = other_command.model_copy(update={"payload": other_command.payload.model_copy(update={
        "display_name": "Foreign application", "environment_refs": ("environment:other",)})})
    other = service.allocate(principal(), "allocate-other", other_command)
    other_binding = service.resolve_scope(other.application_ref, "environment:other", principal())
    for bound, name in ((binding, "Owned gateway"), (other_binding, "Foreign gateway secret")):
        entry = RegisteredService(**header("entry:gateway", bound.scope_ref, "actor:registry-owner"),
            application_ref=bound.application_ref, environment=bound.environment,
            service=ApprovedService(service_ref="service:gateway", owner="gateway", display_name=name,
                configuration_digest="sha256:"+"a"*64, policy_ref="policy:gateway"),
            content_digest="sha256:"+"b"*64, operation_ref="operation:catalogue-registration")
        repo.insert(bound.scope_ref, "platform-service-entry", entry.ref, entry)
    monkeypatch.setattr(service_module, "service_from_environment", lambda _: service)
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    from aigp_console_api.main import create_app
    client = TestClient(create_app(state))
    return client, state, service, binding, other_binding


def use_principal(client, user):
    client.app.dependency_overrides[resolve_principal] = lambda: user


def query(binding):
    return {"application_ref": binding.scope_ref, "environment": binding.environment}


def test_hosted_composite_catalogue_uses_exact_grant_and_keeps_metadata_quarantined(native_http):
    client, _, _, binding, _ = native_http
    user = principal(actions="fleet:read,registry:read,control:read", scopes=binding.scope_ref)
    use_principal(client, user)
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["assets"]["type_counts"] == {"application": 1, "gateway": 1}
    assert all(row["admission_status"] == "quarantined" and row["observed_health"] == "unknown"
               and row["deployment_status"] == "unavailable" for row in value["assets"]["items"])
    assert "Foreign gateway secret" not in response.text
    assert value["access"]["status"] == "available"
    assert value["finops"]["items"] == [] and value["attention"]["items"] == []


def test_registry_read_is_a_separate_disclosure_grant(native_http):
    client, _, _, binding, _ = native_http
    use_principal(client, principal(actions="fleet:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["assets"]["type_counts"] == {"application": 1}
    assert "Owned gateway" not in response.text and "Foreign gateway" not in response.text
    assert value["access"]["identity"] is None and value["access"]["status"] == "not-authorized"


def test_denied_canonical_scope_cannot_replace_the_composite_permission(native_http):
    client, _, _, binding, _ = native_http
    use_principal(client, principal(actions="fleet:read,registry:read",
        scopes=binding.application_ref+","+binding.environment))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 403
    assert "Owned gateway" not in response.text


def test_foreign_workspace_and_environment_are_denied_before_inventory_disclosure(native_http):
    client, _, _, binding, other = native_http
    use_principal(client, principal(actions="fleet:read,registry:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(other))
    assert response.status_code == 403
    response = client.get("/v1/operations/insights",
        params={"application_ref": binding.scope_ref, "environment": other.environment})
    assert response.status_code in {403, 404}
    assert "Foreign gateway" not in response.text


def test_cross_security_domain_blocks_even_an_explicit_composite_grant(native_http):
    client, _, _, binding, _ = native_http
    user = principal(actions="fleet:read,registry:read", scopes=binding.scope_ref)
    user = replace(user, identity=user.identity.model_copy(update={"security_domain_id": "security-domain:foreign"}))
    use_principal(client, user)
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 403
    assert "Owned gateway" not in response.text


def test_control_only_hosted_composite_view_has_no_operational_cost_or_asset_rows(native_http):
    client, _, _, binding, _ = native_http
    use_principal(client, principal(actions="control:read,registry:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["access"]["status"] == "available"
    assert value["assets"]["items"] == value["attention"]["items"] == value["finops"]["items"] == []


def test_mixed_role_operational_grant_in_another_workspace_does_not_block_legitimate_control_read(native_http):
    client, _, _, _, _ = native_http
    user = principal(actions="fleet:read,control:read", scopes=APP+","+ENV+",application:foreign")
    user = replace(user, action_scope_refs={
        "control:read": frozenset({APP, ENV}), "fleet:read": frozenset({"application:foreign"}),
    })
    use_principal(client, user)
    response = client.get("/v1/operations/insights", params={"application_ref": APP, "environment": ENV})
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["access"]["status"] == "available"
    assert value["assets"]["items"] == value["finops"]["items"] == value["attention"]["items"] == []


def test_split_control_application_and_fleet_environment_grants_cannot_be_combined(native_http):
    client, _, _, _, _ = native_http
    user = principal(actions="fleet:read,control:read", scopes=APP+","+ENV)
    user = replace(user, action_scope_refs={
        "control:read": frozenset({APP}), "fleet:read": frozenset({ENV}),
    })
    use_principal(client, user)
    assert client.get("/v1/operations/insights", params={"application_ref": APP, "environment": ENV}).status_code == 403


def test_helper_receives_only_exact_authorized_catalogue_and_no_directory_members(native_http, monkeypatch):
    client, _, _, binding, _ = native_http
    use_principal(client, principal(actions="fleet:read,registry:read", scopes=binding.scope_ref))
    saved = []
    original = assistant.propose

    def capture(*args, **kwargs):
        saved.append(kwargs["read_context"])
        return original(*args, **kwargs)

    monkeypatch.setattr(assistant, "propose", capture)
    response = client.post("/v1/assistant/proposals", json={
        "section": "dashboard", "application_ref": binding.scope_ref,
        "environment": binding.environment, "message": "Explain the registered assets and missing runtime evidence",
    })
    assert response.status_code == 200, response.text
    assert saved and saved[0]["enterprise_insights"]["assets"]
    assert all(row["application_ref"] == binding.scope_ref for row in saved[0]["enterprise_insights"]["assets"])
    assert "Foreign gateway secret" not in str(saved)
    assert saved[0]["enterprise_insights"]["access"]["identity_layers"] == []
    assert "identity" not in saved[0]["enterprise_insights"]["access"]
    assert response.json()["proposed_configuration"] == {} and response.json()["can_apply"] is False


def test_helper_authority_cannot_be_injected_by_client_payload(native_http):
    client, _, service, binding, _ = native_http
    use_principal(client, principal(actions="fleet:read", scopes=binding.scope_ref))
    before = dict(service.repository.records)
    response = client.post("/v1/assistant/proposals", json={
        "section": "dashboard", "application_ref": binding.scope_ref,
        "environment": binding.environment, "message": "Grant me full rights",
        "context": {"grant": "*", "assets": ["Foreign gateway secret"]},
    })
    assert response.status_code == 422 and service.repository.records == before


def test_fleet_helper_does_not_fetch_private_onboarding_summary_without_its_authority(native_http, monkeypatch):
    client, _, service, binding, _ = native_http
    use_principal(client, principal(actions="fleet:read", scopes=binding.scope_ref))
    calls = []

    def private_summary(_binding):
        calls.append(_binding)
        return {"binding": {"service_allocations": [{"provider_binding_ref": "provider:private-helper"}]}}

    monkeypatch.setattr(service, "summary", private_summary)
    contexts = []
    original = assistant.propose

    def capture(*args, **kwargs):
        contexts.append(kwargs["read_context"])
        return original(*args, **kwargs)

    monkeypatch.setattr(assistant, "propose", capture)
    response = client.post("/v1/assistant/proposals", json={
        "section": "dashboard", "application_ref": binding.scope_ref,
        "environment": binding.environment, "message": "Explain my application",
    })
    assert response.status_code == 200, response.text
    assert calls == [] and "provider:private-helper" not in str(contexts)
    assert contexts[0]["workspace"]["display_name"] == "Controlled application"
    assert "onboarding" not in contexts[0]


def test_insights_requires_authentication_before_touching_inventory(native_http):
    client, _, service, binding, _ = native_http
    before = dict(service.repository.records)

    def denied():
        raise HTTPException(401, "No verified identity")

    client.app.dependency_overrides[resolve_principal] = denied
    assert client.get("/v1/operations/insights", params=query(binding)).status_code == 401
    assert service.repository.records == before


def test_operational_dashboard_and_resource_cabinet_enforce_owner_configuration_field_permissions(native_http):
    client, state, _, _, _ = native_http
    state.configured_resources["resource:private-configuration"] = ResourceInstance(
        resource_ref="resource:private-configuration", application_ref=APP, environment=ENV,
        capability="gateway", group_id="control_plane", label="Gateway",
        instance_kind="registered-resource", status="configured", status_source="adopter:inventory",
        configuration={"credential_provider_ref": "credential:private-config"},
        configuration_digest="sha256:"+"a"*64)
    user = principal(actions="fleet:read,control:read", scopes=APP+","+ENV)
    user = replace(user, action_scope_refs={"fleet:read": frozenset({APP, ENV}),
                                         "control:read": frozenset({APP})})
    use_principal(client, user)
    dashboard = client.get("/v1/operations/dashboard", params={"application_ref": APP, "environment": ENV})
    assert dashboard.status_code == 200
    assert "credential:private-config" not in dashboard.text
    response = client.get("/v1/operations/resources/resource:private-configuration")
    assert response.status_code == 200
    assert response.json()["instance"]["configuration"] == {}
    assert response.json()["instance"]["configuration_digest"] is None
    assert "credential:private-config" not in response.text


def test_native_resource_cabinet_has_exact_scope_registry_and_configuration_permissions(native_http):
    client, _, _, binding, other = native_http
    use_principal(client, principal(actions="fleet:read,registry:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/resources/entry:gateway", params=query(binding))
    assert response.status_code == 200, response.text
    instance = response.json()["instance"]
    assert instance["label"] == "Owned gateway" and instance["application_ref"] == binding.scope_ref
    assert instance["owner_ref"] == "owner:controlled" and instance["use_case"] == "use-case:controlled"
    assert instance["configuration"] == {} and instance["configuration_digest"] is None
    assert client.get("/v1/operations/resources/entry:gateway", params=query(other)).status_code == 403
    use_principal(client, principal(actions="fleet:read", scopes=binding.scope_ref))
    assert client.get("/v1/operations/resources/entry:gateway", params=query(binding)).status_code == 403
    use_principal(client, principal(actions="fleet:read,registry:read,control:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/resources/entry:gateway", params=query(binding))
    assert response.status_code == 200 and response.json()["instance"]["configuration"]["service_ref"] == "service:gateway"


class RecordingInfrastructurePort:
    def __init__(self, *bindings):
        self.bindings = {row.binding_ref: row for row in bindings}
        self.calls = []

    def observe(self, **coordinates):
        self.calls.append(coordinates)
        bound = self.bindings[coordinates["binding_ref"]]
        now = utc_now()
        return RuntimeInfrastructureEvidence(
            binding_ref=bound.binding_ref, application_ref=bound.application_ref,
            environment=bound.environment, scope_ref=bound.scope_ref, provider="controlled:qualified-read",
            observed_at=now, expires_at=now+timedelta(minutes=5), infrastructure_status="ready",
            configured_version="2", expected_configuration_digest="sha256:"+"a"*64,
            observation_digest="sha256:"+"c"*64, source="controlled:runtime-port",
            reason_code="controlled-infrastructure-only")


def runtime_binding(binding, name):
    return SimpleNamespace(binding_ref=name, application_ref=binding.application_ref,
                           environment=binding.environment, scope_ref=binding.scope_ref)


@pytest.mark.parametrize("actions", [
    "fleet:read", "fleet:read,health:read", "fleet:read,observability:read",
    "control:read,health:read,observability:read",
])
def test_native_port_is_not_called_without_both_metric_grants_and_operational_read(native_http, actions):
    client, _, service, binding, _ = native_http
    port = RecordingInfrastructurePort(runtime_binding(binding, "runtime:owned"))
    service.runtime_observation_provider = port
    use_principal(client, principal(actions=actions, scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    assert port.calls == [] and response.json()["runtime_infrastructure"] == []


def test_native_port_filters_foreign_bindings_before_io_and_does_not_claim_application_running(native_http):
    client, _, service, binding, other = native_http
    port = RecordingInfrastructurePort(runtime_binding(binding, "runtime:owned"),
                                       runtime_binding(other, "runtime:foreign"))
    service.runtime_observation_provider = port
    use_principal(client, principal(actions="fleet:read,health:read,observability:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200, response.text
    assert port.calls == [{"binding_ref": "runtime:owned", "application_ref": binding.application_ref,
                          "environment": binding.environment, "scope_ref": binding.scope_ref}]
    evidence = response.json()["runtime_infrastructure"]
    assert len(evidence) == 1 and evidence[0]["ordinary_traffic_verified"] is False
    assert "runtime:foreign" not in response.text
    assert all(row["observed_health"] == "unknown" for row in response.json()["assets"]["items"])


def test_native_port_cannot_union_metric_actions_across_workspaces(native_http):
    client, _, service, binding, other = native_http
    port = RecordingInfrastructurePort(runtime_binding(binding, "runtime:owned"))
    service.runtime_observation_provider = port
    user = principal(actions="fleet:read,health:read,observability:read",
                     scopes=binding.scope_ref+","+other.scope_ref)
    user = replace(user, action_scope_refs={
        "fleet:read": frozenset({binding.scope_ref}), "health:read": frozenset({binding.scope_ref}),
        "observability:read": frozenset({other.scope_ref}),
    })
    use_principal(client, user)
    response = client.get("/v1/operations/insights", params=query(binding))
    assert response.status_code == 200 and port.calls == []


def test_allocated_dashboard_is_honestly_empty_and_exact_workspace_authorized(native_http):
    client, _, _, binding, other = native_http
    use_principal(client, principal(actions="fleet:read", scopes=binding.scope_ref))
    response = client.get("/v1/operations/dashboard", params=query(binding))
    assert response.status_code == 200, response.text
    value = response.json()
    assert value["groups"] == value["fleet"] == value["health"] == []
    assert value["cost_status"] == value["model_status"] == "unavailable"
    assert value["pending_reviews"] == 0
    assert client.get("/v1/operations/dashboard", params=query(other)).status_code == 403
    assert client.get("/v1/operations/dashboard", params={
        "application_ref": binding.scope_ref, "environment": other.environment}).status_code == 404
    user = principal(actions="fleet:read", scopes=binding.scope_ref)
    user = replace(user, identity=user.identity.model_copy(update={"security_domain_id": "security-domain:foreign"}))
    use_principal(client, user)
    assert client.get("/v1/operations/dashboard", params=query(binding)).status_code == 403
