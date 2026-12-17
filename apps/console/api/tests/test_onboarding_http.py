"""Actual HTTP authorization, CAS and persisted journeys; controlled providers only."""

from urllib.parse import quote

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from apps.console.api.tests.test_onboarding_contract_config import publication
from apps.console.api.tests.test_onboarding_lifecycle import (
    SCOPE,
    allocation,
    envelope,
    prepared_operation,
    second_approver,
)
from aigp_console_api.auth import resolve_principal
from aigp_console_api.main import create_app
from aigp_console_api.onboarding import service as service_module
from aigp_console_api.onboarding.service import header
from aigp_console_api.onboarding_contracts import (
    ArtifactInventory,
    DraftCreatePayload,
    ReconcilePayload,
    ValidatePayload,
)
from aigp_console_api.state import ConsoleState


def is_onboarding_surface(path):
    return path.startswith(("/v1/onboarding/", "/v1/operations/temporal/")) or path == "/v1/platform/services"


def test_every_new_route_denies_unauthenticated_http_before_accessing_provider(monkeypatch):
    """Independent transport inventory, including routes registered by APIRouter."""
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    service, repo, user, binding, operation, *_ = prepared_operation()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())

    def denied():
        raise HTTPException(401, "Controlled unauthenticated caller")

    app.dependency_overrides[resolve_principal] = denied
    client = TestClient(app)
    before = dict(repo.records)
    touched = set()
    for path, operations in app.openapi()["paths"].items():
        if not is_onboarding_surface(path):
            continue
        actual = path
        for name in ("application_ref", "environment", "draft_ref", "plan_ref", "operation_ref",
                     "artifact_ref", "job_ref", "inventory_ref", "compilation_ref", "contract_ref",
                     "service_binding_ref", "namespace_binding_ref", "queue_binding_ref", "execution_binding_ref"):
            value = binding.application_ref if name == "application_ref" else (
                binding.environment if name == "environment" else "controlled:" + name)
            actual = actual.replace("{" + name + "}", quote(value, safe=""))
        for method in operations:
            if method.upper() not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            response = client.request(method, actual, json={} if method != "get" else None,
                                      params={"application_ref": binding.application_ref,
                                              "environment": binding.environment,
                                              "scope_ref": SCOPE},
                                      headers={"Idempotency-Key": "controlled-denied"})
            assert response.status_code == 401, (method, path, response.text)
            touched.add((method.upper(), path))
    expected = {(method.upper(), path) for path, operations in app.openapi()["paths"].items()
                if is_onboarding_surface(path) for method in operations
                if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"}}
    assert touched == expected and len(touched) >= 50
    assert repo.records == before


def test_scoped_onboarding_http_commands_persist_original_replies_and_enforce_cas(monkeypatch):
    service, repo, user, binding, operation, adapter, _, apply_command = prepared_operation()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    app.dependency_overrides[resolve_principal] = lambda: user
    client = TestClient(app)
    prefix = f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}"

    def call(method, path, body=None, status=200, key="controlled-http", principal=None):
        app.dependency_overrides[resolve_principal] = lambda: principal or user
        response = client.request(method, path, json=body,
                                  headers={"Idempotency-Key": key})
        assert response.status_code == status, response.text
        return response.json()

    assert call("GET", "/v1/onboarding/allocation-policies")["items"]
    registration = call("POST", "/v1/onboarding/applications",
                        allocation().model_dump(mode="json"), 201, "allocate-1")
    assert registration["application_ref"] == binding.application_ref
    assert call("GET", "/v1/onboarding/applications?scope_ref=organisation:controlled")["items"]
    assert call("GET", f"/v1/platform/services?scope_ref={SCOPE}") == {"items": [], "next_cursor": None}
    assert call("GET", prefix)["admission"]["state"] == "quarantined"
    values = {"source_revision": "controlled-source", "sdk_release_ref": "sdk:controlled",
              "selected_capability_ids": ["contracts"], "system_manifest_ref": "manifest:controlled",
              "partner_mode": "controlled"}
    draft = call("POST", prefix + "/drafts",
                 envelope(DraftCreatePayload, values).model_dump(mode="json"), 201, "http-draft-create")
    assert call("GET", prefix + "/drafts")["items"][0]["ref"] == draft["ref"]
    assert call("GET", prefix + "/drafts/" + draft["ref"]) == draft
    update = envelope(DraftCreatePayload, {**values, "source_revision": "controlled-next"},
                      revision=draft["revision"], subject=draft["ref"]).model_dump(mode="json")
    changed = call("PATCH", prefix + "/drafts/" + draft["ref"], update, key="http-draft-update")
    assert changed["revision"] == draft["revision"] + 1
    call("PATCH", prefix + "/drafts/" + draft["ref"], update, 409, "http-stale-update")
    assert call("PATCH", prefix + "/drafts/" + draft["ref"], update, key="http-draft-update") == changed
    validation = envelope(ValidatePayload, {}, revision=changed["revision"],
                          subject=changed["ref"]).model_dump(mode="json")
    call("POST", prefix + "/drafts/" + draft["ref"] + "/validate", validation, 503, "http-validate-closed")
    projection = call("GET", prefix + "/plans/" + operation.plan_ref)
    assert projection["status"]["operation_ref"] == operation.ref
    plan_payload = {"schema_version": "aigp.onboarding.v1", "expected_revision": 0,
                    "payload": {"purpose": "bootstrap", "subject": projection["plan"]["subject"]}}
    new_plan = call("POST", prefix + "/plans", plan_payload, 201, "http-plan")
    decision = {"schema_version": "aigp.onboarding.v1", "expected_revision": new_plan["status_revision"],
                "subject_ref": new_plan["status"]["ref"],
                "payload": {"plan_digest": new_plan["plan"]["plan_digest"], "decision": "approve",
                            "reason_code": "controlled_review"}}
    approved = call("POST", prefix + "/plans/" + new_plan["plan"]["ref"] + "/approval",
                    decision, key="http-approval", principal=second_approver(user))
    assert approved["eligibility"] == "approved"
    applied = call("POST", prefix + "/plans/" + new_plan["plan"]["ref"] + "/apply", {
        "schema_version": "aigp.onboarding.v1", "expected_revision": approved["status_revision"],
        "subject_ref": approved["status"]["ref"], "payload": {
            "plan_digest": approved["plan"]["plan_digest"], "approval_ref": approved["status"]["approval_ref"],
        },
    }, 202, "http-apply")
    assert applied["state"] == "queued"
    for path in ("/activation-plans", "/retirement-plans"):
        call("POST", prefix + path, plan_payload, 422, "http-wrong-purpose" + path)
    assert call("POST", prefix + "/plans/" + operation.plan_ref + "/apply",
                apply_command.model_dump(mode="json"), 202, "apply-1")["revision"] == operation.revision
    assert call("GET", prefix + "/operations/" + operation.ref)["operation"]["state"] == "queued"
    assert call("GET", prefix + "/jobs/" + operation.job_ref)["operation_ref"] == operation.ref
    assert call("GET", prefix + "/operations/" + operation.ref + "/events")["items"]
    reconcile = envelope(ReconcilePayload, {"mode": "read_back_only"},
                         revision=operation.revision, subject=operation.ref)
    call("POST", prefix + "/operations/" + operation.ref + "/reconcile",
         reconcile.model_dump(mode="json"), 409, "http-queued-reconcile")
    call("GET", prefix + "/artifacts/artifact:foreign", status=404)
    descriptor = service.plan_projection(binding, operation.plan_ref)["plan"].subject.input_artifact
    inventory = ArtifactInventory(**header(descriptor.artifact_ref, SCOPE, "publisher:controlled"),
                                  artifact=descriptor)
    repo.insert(SCOPE, "artifact", inventory.ref, inventory)
    response = client.get(prefix + "/artifacts/" + descriptor.artifact_ref)
    assert response.status_code == 200 and response.content == repo.get_artifact(SCOPE, descriptor)
    assert response.headers["etag"] == '"' + descriptor.digest + '"'
    assert adapter.starts == 0


def test_contract_and_configuration_http_editing_uses_trusted_schema_inventory(monkeypatch):
    service, repo, user, binding, operation, *_ = prepared_operation()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    app.dependency_overrides[resolve_principal] = lambda: user
    domain = service.contract_configuration_service
    _, publication_inputs = publication()
    domain.schema_resolver = lambda bound, ref: publication_inputs["schemas"].get(ref)
    prefix = f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}"
    client = TestClient(app)

    def call(method, suffix, payload=None, revision=0, subject=None, status=200, key="domain-read"):
        body = None if payload is None else {
            "schema_version": "aigp.onboarding.v1", "expected_revision": revision,
            "subject_ref": subject, "payload": payload,
        }
        response = client.request(method, prefix + suffix, json=body,
                                  headers={"Idempotency-Key": key})
        assert response.status_code == status, response.text
        return response.json()

    assert len(call("GET", "/schema-inventory")["schemas"]) == 29
    assert call("GET", "/source-model-inventories")["items"] == []
    descriptor = service.plan_projection(binding, operation.plan_ref)["plan"].subject.input_artifact.model_dump(mode="json")
    call("POST", "/source-model-inventories",
         {"schema_manifest": descriptor, "source_model_attestation": descriptor},
         status=503, key="source-import-closed")
    call("GET", "/source-model-inventories/inventory:foreign", status=404)
    assert call("GET", "/configuration/authoring-choices")["installed_owner_schemas"]
    contract_payload = publication_inputs["values"].model_dump(mode="json")
    contract = call("POST", "/contract-drafts", contract_payload, status=201, key="contract-create")
    assert call("GET", "/contract-drafts")["items"][0]["ref"] == contract["ref"]
    assert call("GET", "/contract-drafts/" + contract["ref"]) == contract
    updated = call("PUT", "/contract-drafts/" + contract["ref"], contract_payload,
                   contract["revision"], contract["ref"], key="contract-update")
    validation = call("POST", "/contract-drafts/" + contract["ref"] + "/validate", {},
                      updated["revision"], updated["ref"], key="contract-validate")
    assert validation["schema_valid"] is True and validation["publication_ready"] is False
    call("GET", "/contract-versions/contract:foreign", status=404)
    config_payload = {
        "selected_capabilities": ["gateway"], "owner_schema_refs": {"gateway": "schema:gateway"},
        "application_values": {"gateway": {}}, "target_binding_ref": "target:controlled",
    }
    config = call("POST", "/configuration-drafts", config_payload, status=201, key="config-create")
    assert call("GET", "/configuration-drafts")["items"][0]["ref"] == config["ref"]
    assert call("GET", "/configuration-drafts/" + config["ref"]) == config
    changed = call("PUT", "/configuration-drafts/" + config["ref"], config_payload,
                   config["revision"], config["ref"], key="config-update")
    call("POST", "/configuration-drafts/" + config["ref"] + "/compile",
         {"source_subject_ref": "source:controlled", "parent_read_set_refs": [],
          "target_binding_ref": "target:controlled"}, changed["revision"], changed["ref"],
         status=503, key="config-compile-closed")
    call("GET", "/configuration-compilations/compilation:foreign", status=404)


@pytest.mark.parametrize("path", [
    "/v1/onboarding/applications/application:controlled/environments/environment:controlled/drafts",
    "/v1/onboarding/applications/application:controlled/environments/environment:controlled/configuration-drafts",
])
def test_new_http_mutations_reject_duplicate_keys_and_undeclared_actor_fields(monkeypatch, path):
    service, repo, user, binding, *_ = prepared_operation()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    app.dependency_overrides[resolve_principal] = lambda: user
    client = TestClient(app)
    before = dict(repo.records)
    response = client.post(path, content=b'{"payload":{},"payload":{},"expected_revision":0}',
                           headers={"Content-Type": "application/json", "Idempotency-Key": "invalid"})
    assert response.status_code == 422
    response = client.post(path, json={"schema_version": "aigp.onboarding.v1", "expected_revision": 0,
                                      "payload": {}, "actor_ref": "principal:forged"},
                           headers={"Idempotency-Key": "invalid"})
    assert response.status_code == 422
    assert repo.records == before


def test_temporal_invalid_command_never_echoes_accidental_secret_or_records_it(monkeypatch):
    service, repo, user, binding, *_ = prepared_operation()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    state = ConsoleState()
    app = create_app(state)
    app.dependency_overrides[resolve_principal] = lambda: user
    before = (dict(repo.records), repr(state))
    marker = "controlled-secret-value-DO-NOT-ECHO"
    response = TestClient(app).post(
        "/v1/operations/temporal/services/service:controlled/routing-plans",
        params={"application_ref": binding.application_ref, "environment": binding.environment},
        headers={"Idempotency-Key": "controlled-rejected-routing"},
        json={
            "schema_version": "aigp.onboarding.v1", "subject_ref": "service:controlled", "expected_revision": 1,
            "payload": {"namespace_binding_ref": "namespace:controlled", "worker_deployment_ref": "worker:controlled",
                        "candidate_ref": "candidate:controlled", "routing": {"mode": "current", "build_id": "build:controlled"},
                        "reason_code": "CANARY_CERTIFIED_RELEASE", "accidental_secret": marker},
        },
    )
    assert response.status_code == 422
    assert response.json() == {"detail": {
        "code": "temporal_field_invalid", "message": "One or more fields do not match the approved schema.",
        "retriable": False, "owning_capability": "temporal",
        "field_errors": [{"path": ["body", "payload", "[undeclared]"], "reason_code": "extra_forbidden"}],
    }}
    assert marker not in response.text and "accidental_secret" not in response.text
    assert (repo.records, repr(state)) == before


def test_exact_artifact_ref_does_not_bypass_owner_read_actions_or_scope(monkeypatch):
    from dataclasses import replace

    service, repo, user, binding, operation, *_ = prepared_operation()
    artifact = service.plan_projection(binding, operation.plan_ref)["plan"].subject.input_artifact
    repo.insert(SCOPE, "artifact", artifact.artifact_ref, ArtifactInventory(
        **header(artifact.artifact_ref, SCOPE, "publisher:controlled"), artifact=artifact,
        required_read_actions=("configuration:read",)))
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    path = f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}/artifacts/{artifact.artifact_ref}"
    client = TestClient(app)
    read_only = replace(user, actions=frozenset({"onboarding:read"}),
                        scope_refs=frozenset({SCOPE}),
                        action_scope_refs={"onboarding:read": frozenset({SCOPE})})
    app.dependency_overrides[resolve_principal] = lambda: read_only
    assert client.get(path).status_code == 403
    foreign_owner_grant = replace(read_only, actions=frozenset({"onboarding:read", "configuration:read"}),
        action_scope_refs={**read_only.action_scope_refs, "configuration:read": frozenset({"scope:foreign"})})
    app.dependency_overrides[resolve_principal] = lambda: foreign_owner_grant
    assert client.get(path).status_code == 403
    owner_reader = replace(foreign_owner_grant, action_scope_refs={
        "onboarding:read": frozenset({SCOPE}), "configuration:read": frozenset({SCOPE}),
    })
    app.dependency_overrides[resolve_principal] = lambda: owner_reader
    response = client.get(path)
    assert response.status_code == 200 and response.content == repo.get_artifact(SCOPE, artifact)
    default_ref = "artifact:default-protection"
    default_artifact = artifact.model_copy(update={"artifact_ref": default_ref})
    repo.put_artifact(SCOPE, default_artifact, response.content)
    repo.insert(SCOPE, "artifact", default_ref, ArtifactInventory(
        **header(default_ref, SCOPE, "publisher:controlled"), artifact=default_artifact))
    assert client.get(path.replace(artifact.artifact_ref, default_ref)).status_code == 403
    assert repo.get(SCOPE, "artifact", default_ref, ArtifactInventory).required_read_actions == (
        "onboarding:artifact:read",)


def test_invalid_dynamic_map_key_is_not_echoed_in_new_schema_error_paths(monkeypatch):
    service, repo, user, binding, *_ = prepared_operation()
    monkeypatch.setattr(service_module, "service_from_environment", lambda state: service)
    app = create_app(ConsoleState())
    app.dependency_overrides[resolve_principal] = lambda: user
    marker = "controlled-accidental-secret-map-key"
    before = dict(repo.records)
    response = TestClient(app).post(
        f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}/configuration-drafts",
        headers={"Idempotency-Key": "controlled-bad-map"},
        json={"schema_version": "aigp.onboarding.v1", "expected_revision": 0, "payload": {
            "selected_capabilities": ["gateway"], "owner_schema_refs": {"gateway": "schema:gateway"},
            "application_values": {marker: []}, "target_binding_ref": "target:controlled",
        }},
    )
    assert response.status_code == 422 and marker not in response.text
    assert response.json()["detail"]["field_errors"] == [{
        "path": ["body", "payload", "application_values"], "reason_code": "dict_type",
    }]
    assert repo.records == before
