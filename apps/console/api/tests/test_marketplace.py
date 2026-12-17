"""Controlled end-to-end catalogue, editable projects and certification fences."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentic_harness.control_plane.registry.marketplace import AssetDependency
from agentic_harness.core.control_profiles import ControlProfileManifest
from agentic_harness_delivery.development import (
    GenerationSpec,
    LockedAsset,
    TemplateFile,
    generate,
)
from agentic_harness_delivery.development.__main__ import write_bundle
from agentic_harness_delivery.development.generator import digest
from agentic_harness_delivery.development.templates import generic_templates
from apps.console.api.tests.test_console_api import control_manifest, system_manifest
from apps.console.api.tests.test_onboarding_lifecycle import (
    envelope,
    fixture_service,
    principal,
)
from aigp_console_api.auth import resolve_principal
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ControlActivation,
    EvidenceProjection,
)
from aigp_console_api.marketplace import (
    REQUIRED_CHECKS,
    MarketplaceService,
    assert_candidate_eligible,
    certify_lineage,
    ci_detail,
    lineage_snapshot,
)
from aigp_console_api.marketplace_contracts import (
    AssetTransition,
    AssetVerification,
    BindProject,
    CatalogueVersion,
    EditProject,
    GenerateProject,
    ProjectGeneration,
    PublishAsset,
)
from aigp_console_api.marketplace_routes import register_marketplace_routes
from aigp_console_api.onboarding.service import INDEX_SCOPE, actor, binding_key, header
from aigp_console_api.onboarding_contracts import (
    ScopeBindingIndex,
    content_digest,
)
from aigp_console_api.operations_contracts import BuildChoices, BuildSetup, ResourceInstance
from aigp_console_api.state import ConsoleState


class ControlledVerifier:
    def verify(self, *, scope_ref, manifest, template, manifest_digest, reviewer_ref):
        now = datetime.now(UTC)
        return AssetVerification(**header("verification:controlled", scope_ref, "verifier:controlled", now=now),
            manifest_digest=manifest_digest, artifact_digest=manifest.artifact.digest,
            signature_ref=manifest.provenance.signature_ref, attestation_ref=manifest.provenance.attestation_ref,
            checks=tuple(sorted(REQUIRED_CHECKS)), evidence_refs=("evidence:controlled-signature-and-tests",),
            expires_at=now + timedelta(hours=1), validation_scope="controlled")


def setup():
    onboarding, repo, _user, scope = fixture_service()
    publisher = principal(subject="publisher", actions="marketplace:read,marketplace:publish,marketplace:generate,marketplace:download,build:edit,build:submit-ci")
    reviewer = principal(subject="reviewer", actions="marketplace:read,marketplace:review")
    state = ConsoleState()
    profile = ControlProfileManifest.model_validate({**control_manifest(), "scope_ref": scope.application_ref})
    state.profiles[profile.ref] = profile
    state.activations[scope.application_ref] = ControlActivation(profile_ref=profile.ref, digest=profile.digest,
        activated_by_ref="principal:controlled", authorization_decision_ref="authorization:controlled",
        activated_at=datetime.now(UTC))
    system = AgenticSystemManifest.model_validate({**system_manifest(control_ref=profile.ref, digest=profile.digest),
                                                   "application_ref": scope.application_ref, "environment": "controlled"})
    state.systems[system.system_ref] = system
    state.configured_build_choices[scope.application_ref] = BuildChoices(runtime_refs=("runtime:agentcore@1",),
        sdk_refs=("sdk:aigp-python@0.3.0",), orchestration_refs=("orchestration:sync@1",),
        identity_refs=("identity:workload@1",), budget_profile_refs=("finops:default@1",),
        gate_refs=("ci:release@1",), evaluation_profile_refs=("evaluation:release@1",))
    state.build_setups[system.system_ref] = BuildSetup(system_ref=system.system_ref, application_ref=scope.application_ref,
        use_case="Generic application", owner_ref="owner:controlled", runtime_ref="runtime:agentcore@1",
        sdk_ref="sdk:aigp-python@0.3.0", orchestration_ref="orchestration:sync@1",
        identity_ref="identity:workload@1", budget_profile_ref="finops:default@1",
        required_gate_refs=("ci:release@1",), evaluation_profile_refs=("evaluation:release@1",),
        version=1, digest=content_digest("controlled-build-setup"), updated_at=datetime.now(UTC), updated_by_ref=actor(publisher))
    for capability in ("gateway", "registry"):
        ref = "resource:" + capability
        state.configured_resources[ref] = ResourceInstance(resource_ref=ref, capability=capability, group_id="control_plane",
            label=capability.title(), application_ref=scope.application_ref, environment="controlled",
            instance_kind="configured-binding", status="configured", status_source="controlled", version="1")
    service = MarketplaceService(onboarding, state, verifier=ControlledVerifier())
    # Parent integration adds this declared slot.
    state.marketplace_service = service
    return service, repo, scope, publisher, reviewer, state, system


def approved(service, scope, publisher, reviewer, *, template_index=0, version="1.0.0"):
    manifest, template = generic_templates(publisher_ref=actor(publisher), owner_ref="owner:controlled",
        sdk_release="0.3.0", runtime_ref="runtime:agentcore@1", orchestration_ref="orchestration:sync@1",
        gate_ref="ci:release@1")[template_index]
    if version != "1.0.0":
        manifest = manifest.model_copy(update={"version": version, "release_notes": "Reviewed upgrade"})
    pub = envelope(PublishAsset, {"manifest": manifest, "template": template})
    asset = service.publish(scope, publisher, "publish-" + str(template_index) + "-" + version, pub)
    submitted = envelope(AssetTransition, {"state": "submitted", "reason": "Controlled review"},
                         revision=asset.revision, subject=asset.ref)
    asset = service.transition(scope, publisher, "submit-" + asset.ref, submitted, asset.ref)
    decision = envelope(AssetTransition, {"state": "approved", "reason": "Controlled evidence only"},
                        revision=asset.revision, subject=asset.ref)
    return service.transition(scope, reviewer, "review-" + asset.ref, decision, asset.ref)


def generated(service, scope, publisher, asset, system, *, adapter="adapter:aigp-callable@1", previous=None, key="generate"):
    request = envelope(GenerateProject, {"asset_version_ref": asset.ref, "project_name": "generic_application",
        "system_ref": system.system_ref, "adapter_ref": adapter, "previous_generation_ref": previous})
    return service.generate_project(scope, publisher, key, request)


def test_two_generic_templates_generation_is_repeatable_and_cli_portable(tmp_path):
    service, _repo, scope, publisher, reviewer, _state, system = setup()
    bundles = []
    for index in (0, 1):
        asset = approved(service, scope, publisher, reviewer, template_index=index)
        first = generated(service, scope, publisher, asset, system, key=f"generate-{index}-1")
        again = generated(service, scope, publisher, asset, system, key=f"generate-{index}-2")
        assert first.ref != again.ref and first.bundle == again.bundle
        assert "aigp-agentic-harness==0.3.0" in next(file.content for file in first.bundle.files if file.path == "requirements.txt")
        assert first.spec.binding_refs["gateway"] == "resource:gateway"
        path = tmp_path / f"application_{index}"
        write_bundle(path, first.bundle)
        assert (path / "application.py").is_file()
        with pytest.raises(ValueError, match="never overwritten"):
            write_bundle(path, first.bundle)
        bundles.append(first.bundle.bundle_digest)
    assert bundles[0] != bundles[1]


def test_artifact_tampering_review_separation_and_closed_approval():
    service, repo, scope, publisher, reviewer, _state, system = setup()
    manifest, template = generic_templates(publisher_ref=actor(publisher), owner_ref="owner:controlled",
        sdk_release="0.3.0", runtime_ref="runtime:agentcore@1", orchestration_ref="orchestration:sync@1", gate_ref="ci:release@1")[0]
    changed = template.model_copy(update={"files": (TemplateFile(path="GUIDE.md", content="tampered"),)})
    with pytest.raises(HTTPException) as error:
        service.publish(scope, publisher, "tampered", envelope(PublishAsset, {"manifest": manifest, "template": changed}))
    assert error.value.status_code == 422 and not service.list_assets(scope).items
    row = service.publish(scope, publisher, "publish", envelope(PublishAsset, {"manifest": manifest, "template": template}))
    request = envelope(AssetTransition, {"state": "submitted", "reason": "Review"}, revision=row.revision, subject=row.ref)
    row = service.transition(scope, publisher, "submit", request, row.ref)
    decision = envelope(AssetTransition, {"state": "approved", "reason": "Review"}, revision=row.revision, subject=row.ref)
    with pytest.raises(HTTPException) as denied:
        service.transition(scope, publisher, "self-review", decision, row.ref)
    assert denied.value.status_code == 403
    service.verifier = None
    with pytest.raises(HTTPException) as closed:
        service.transition(scope, reviewer, "no-verifier", decision, row.ref)
    assert closed.value.status_code == 503
    with pytest.raises(HTTPException):
        generated(service, scope, publisher, row, system)
    assert repo.get(scope.scope_ref, "marketplace-asset", row.ref, CatalogueVersion).state == "submitted"


def test_exact_scope_inventory_cursor_and_download_authorization():
    service, repo, scope, publisher, reviewer, state, system = setup()
    first = approved(service, scope, publisher, reviewer)
    approved(service, scope, publisher, reviewer, template_index=1)
    second = scope.model_copy(update={"scope_ref": "application-environment:second", "application_ref": "application:second",
                                     "ref": "environment-binding:second"})
    repo.insert(second.scope_ref, "binding", second.ref, second)
    index = ScopeBindingIndex(**header(binding_key(second.application_ref, second.environment), INDEX_SCOPE, "principal:controlled"),
        application_ref=second.application_ref, environment=second.environment,
        binding_scope_ref=second.scope_ref, environment_binding_ref=second.ref)
    repo.insert(INDEX_SCOPE, "binding-index", index.ref, index)
    assert service.list_assets(second).items == ()
    with pytest.raises(HTTPException) as invisible:
        service.record(second, "marketplace-asset", first.ref, CatalogueVersion)
    assert invisible.value.status_code == 404
    page = service.list_assets(scope, limit=1)
    assert len(page.items) == 1 and page.has_more
    with pytest.raises(HTTPException):
        service.list_assets(second, cursor=page.next_cursor)
    with pytest.raises(HTTPException):
        service.list_assets(scope, cursor=page.next_cursor, state="approved")
    app = FastAPI()
    register_marketplace_routes(app, service.onboarding, state)
    app.state.marketplace_service.verifier = ControlledVerifier()
    restricted = principal(subject="reader", actions="marketplace:read", scopes=scope.scope_ref)
    app.dependency_overrides[resolve_principal] = lambda: restricted
    client = TestClient(app)
    prefix = f"/v1/marketplace/applications/{scope.application_ref}/environments/{scope.environment}"
    assert client.get(prefix + "/assets").status_code == 200
    assert client.get(prefix + "/assets/" + first.ref + "/artifact").status_code == 403
    assert client.get(f"/v1/marketplace/applications/{second.application_ref}/environments/{second.environment}/assets").status_code == 403
    assert client.post(prefix + "/assets", content='{"x":1,"x":2}', headers={"Content-Type": "application/json"}).status_code == 422


def test_edits_preserve_controls_and_source_lock_nominates_via_existing_ci_only():
    service, _repo, scope, publisher, reviewer, state, system = setup()
    asset = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, asset, system)
    values = list(row.bundle.files)
    index = next(i for i, file in enumerate(values) if file.path == "ci.json")
    values[index] = TemplateFile(path="ci.json", content="{}")
    with pytest.raises(HTTPException):
        service.edit_project(scope, publisher, "bad-edit", envelope(EditProject, {"files": values}, revision=row.revision), row.ref)
    values = tuple(TemplateFile(path=file.path, content=file.content + "\n# application-owned edit\n" if file.path == "application.py" else file.content) for file in row.bundle.files)
    edit_command = envelope(EditProject, {"files": values}, revision=row.revision, subject=row.ref)
    row = service.edit_project(scope, publisher, "edit", edit_command, row.ref)
    original_edit_response = row
    source = envelope(BindProject, {"source_revision": "commit:application1", "source_digest": digest(b"actual checked-out source")},
                      revision=row.revision, subject=row.ref)
    row = service.bind_project(scope, publisher, "bind", source, row.ref)
    # Idempotent replies stay original even after later source/lifecycle changes.
    assert service.edit_project(scope, publisher, "edit", edit_command, row.ref) == original_edit_response
    detail = ci_detail(state, system, row.source_revision)
    assert detail["marketplace_lineage_snapshot"]["edited_digest"] == row.edited_digest
    with pytest.raises(HTTPException):
        ci_detail(state, system, "different-source")
    job = SimpleNamespace(journey_ref="journey:controlled")
    candidate = SimpleNamespace(system_ref=system.system_ref, source_revision=row.source_revision,
        evidence_refs=("evidence:source",), marketplace_lineage_snapshot=detail["marketplace_lineage_snapshot"])
    with pytest.raises(ValueError, match="actual source"):
        certify_lineage(state, job, detail, candidate)
    state.evidence["evidence:source"] = EvidenceProjection(evidence_ref="evidence:source",
        journey_ref=job.journey_ref, category="Controlled source check", outcome="passed", producer="controlled-ci",
        observed_at=datetime.now(UTC), attributes={"marketplace_lineage_digest": detail["marketplace_lineage_digest"],
                                                "source_digest": row.source_digest})
    assert certify_lineage(state, job, detail, candidate) is candidate
    assert_candidate_eligible(state, candidate, system)
    revoked = envelope(AssetTransition, {"state": "revoked", "reason": "Controlled incident"},
                       revision=asset.revision, subject=asset.ref)
    service.transition(scope, reviewer, "revoke", revoked, asset.ref)
    with pytest.raises(HTTPException) as blocked:
        assert_candidate_eligible(state, candidate, system)
    assert blocked.value.status_code == 409
    assert not state.candidates and not state.jobs  # Kit never deploys or certifies.


def test_incompatible_versions_paths_dependencies_and_current_approval():
    service, repo, scope, publisher, reviewer, _state, system = setup()
    asset = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, asset, system)
    with pytest.raises(ValidationError):
        TemplateFile(path="../../escape.py", content="")
    with pytest.raises(ValidationError):
        TemplateFile(path="/escape.py", content="")
    with pytest.raises(ValidationError):
        GenerationSpec.model_validate({**row.spec.model_dump(mode="json"), "binding_refs": {**row.spec.binding_refs, "gateway": "resource:replacement"}})
    lock = LockedAsset(manifest=asset.manifest, manifest_digest=asset.manifest_digest, artifact=service._template(scope, asset))
    changed = row.spec.model_copy(update={"sdk_release": "9.9.9"})
    with pytest.raises(ValueError, match="unsupported"):
        generate(changed, (lock,))
    expired = asset.verification.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    repo.replace(scope.scope_ref, "marketplace-asset", asset.ref, asset.model_copy(update={
        "revision": asset.revision + 1, "verification": expired}), asset.revision)
    with pytest.raises(HTTPException):
        generated(service, scope, publisher, asset, system, key="expired")


def test_upgrade_is_a_reviewed_diff_not_an_automatic_mutation():
    service, _repo, scope, publisher, reviewer, _state, system = setup()
    old = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, old, system)
    new = approved(service, scope, publisher, reviewer, version="1.1.0")
    preview = service.upgrade(scope, row.ref, new.ref)
    assert preview.requires_generation_and_ci and not preview.affects_running_workloads
    next_row = generated(service, scope, publisher, new, system, previous=row.ref, key="upgrade")
    assert next_row.previous_generation_ref == row.ref
    assert row.bundle.asset_lock[0]["version"] == "1.0.0"
    assert next_row.bundle.asset_lock[0]["version"] == "1.1.0"


@pytest.mark.parametrize("unsafe", ["../../escape.py", "/escape.py", "a\\b.py", ".git/config", "a/./b.py", "CON.py", "a/NUL", "a.", "a//b.py", "a/\x00b"])
def test_renderer_rejects_escape_and_nonportable_paths(unsafe):
    with pytest.raises(ValidationError):
        TemplateFile(path=unsafe, content="literal publisher content")


def test_missing_dependency_rejects_generation_before_any_file_is_written():
    service, _repo, scope, publisher, reviewer, _state, system = setup()
    asset = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, asset, system)
    manifest = asset.manifest.model_copy(update={"dependencies": (AssetDependency(
        asset_ref="asset:missing", version="1.0.0", manifest_digest=digest(b"missing")),)})
    locked = LockedAsset(manifest=manifest, manifest_digest=content_digest(manifest),
        artifact=service._template(scope, asset))
    with pytest.raises(ValueError, match="Required dependency"):
        generate(row.spec, (locked,))


def test_source_index_failure_cannot_reopen_a_legacy_ci_bypass(monkeypatch):
    service, repo, scope, publisher, reviewer, state, system = setup()
    asset = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, asset, system)
    command = envelope(BindProject, {"source_revision": "commit:application", "source_digest": digest(b"application")},
                       revision=row.revision, subject=row.ref)
    transaction = repo.transaction
    def fail_once(writes):
        if any(write.kind == "marketplace-selection" for write in writes):
            raise HTTPException(503, "Controlled transaction failure")
        transaction(writes)
    monkeypatch.setattr(repo, "transaction", fail_once)
    with pytest.raises(HTTPException) as failed:
        service.bind_project(scope, publisher, "retry-source", command, row.ref)
    assert failed.value.status_code == 503
    with pytest.raises(HTTPException) as closed:
        ci_detail(state, system, "commit:application")
    assert closed.value.status_code == 404
    monkeypatch.setattr(repo, "transaction", transaction)
    bound = service.bind_project(scope, publisher, "retry-source", command, row.ref)
    assert ci_detail(state, system, bound.source_revision)["marketplace_lineage_snapshot"]["generation_ref"] == row.ref


def test_source_compare_and_swap_preserves_exact_candidate_lineage():
    service, _repo, scope, publisher, reviewer, state, system = setup()
    asset = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, asset, system)
    first = envelope(BindProject, {"source_revision": "commit:first", "source_digest": digest(b"first")},
                     revision=row.revision, subject=row.ref)
    bound = service.bind_project(scope, publisher, "first-bind", first, row.ref)
    stale = envelope(BindProject, {"source_revision": "commit:second", "source_digest": digest(b"second")},
                     revision=row.revision, subject=row.ref)
    with pytest.raises(HTTPException) as conflict:
        service.bind_project(scope, publisher, "stale-bind", stale, row.ref)
    assert conflict.value.status_code == 409
    assert ci_detail(state, system, bound.source_revision)["marketplace_lineage_snapshot"] == lineage_snapshot(bound)
    changed = state.build_setups[system.system_ref].model_copy(update={"sdk_ref": "sdk:aigp-python@99.0.0"})
    state.build_setups[system.system_ref] = changed
    with pytest.raises(HTTPException) as incompatible:
        ci_detail(state, system, bound.source_revision)
    assert incompatible.value.status_code == 409


def test_verification_refresh_keeps_the_version_immutable_and_revocation_is_terminal():
    service, _repo, scope, publisher, reviewer, _state, _system = setup()
    asset = approved(service, scope, publisher, reviewer)
    refresh = envelope(AssetTransition, {"state": "approved", "reason": "Fresh controlled verification"},
                       revision=asset.revision, subject=asset.ref)
    updated = service.transition(scope, reviewer, "refresh", refresh, asset.ref)
    assert updated.manifest == asset.manifest and updated.manifest_digest == asset.manifest_digest
    revoked = service.transition(scope, reviewer, "revoke", envelope(AssetTransition,
        {"state": "revoked", "reason": "Controlled incident"}, revision=updated.revision, subject=asset.ref), asset.ref)
    with pytest.raises(HTTPException) as terminal:
        service.transition(scope, reviewer, "unrevoke", envelope(AssetTransition,
            {"state": "approved", "reason": "No silent resurrection"}, revision=revoked.revision, subject=asset.ref), asset.ref)
    assert terminal.value.status_code == 409


def test_every_marketplace_http_route_authenticates_before_owner_storage_access():
    service, repo, scope, _publisher, _reviewer, state, _system = setup()
    app = FastAPI()
    register_marketplace_routes(app, service.onboarding, state)
    def denied():
        raise HTTPException(401, "Controlled unauthenticated caller")
    app.dependency_overrides[resolve_principal] = denied
    client = TestClient(app)
    before = dict(repo.records)
    observed = set()
    for path, operations in app.openapi()["paths"].items():
        actual = path.replace("{application_ref}", scope.application_ref).replace("{environment}", scope.environment)
        actual = actual.replace("{asset_version_ref}", "asset-version:controlled").replace("{generation_ref}", "generation:controlled")
        for method in operations:
            if method.upper() not in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
                continue
            response = client.request(method, actual, json={} if method != "get" else None,
                                      headers={"Idempotency-Key": "controlled-denied"},
                                      params={"asset_version_ref": "asset-version:controlled"})
            assert response.status_code == 401, (method, path, response.text)
            observed.add((method.upper(), path))
    assert observed == marketplace_http_inventory(app) and repo.records == before


def test_builder_http_commands_use_real_scoped_build_grants_and_do_not_leak_source():
    service, repo, scope, publisher, reviewer, state, system = setup()
    asset = approved(service, scope, publisher, reviewer)
    row = generated(service, scope, publisher, asset, system)
    app = FastAPI()
    register_marketplace_routes(app, service.onboarding, state)
    app.state.marketplace_service.verifier = ControlledVerifier()
    client = TestClient(app)
    prefix = f"/v1/marketplace/applications/{scope.application_ref}/environments/{scope.environment}"
    actions = {"marketplace:read", "marketplace:download", "marketplace:generate",
               "build:edit", "build:submit-ci"}
    requests = (
        ("POST", "/generations", envelope(GenerateProject, {
            "asset_version_ref": asset.ref, "project_name": "http_project",
            "system_ref": system.system_ref, "adapter_ref": "adapter:aigp-callable@1"})),
        ("PATCH", f"/generations/{row.ref}", envelope(EditProject, {"files": row.bundle.files},
            revision=row.revision, subject=row.ref)),
        ("POST", f"/generations/{row.ref}/source", envelope(BindProject, {
            "source_revision": "http-commit", "source_digest": digest(b"http-source")},
            revision=row.revision, subject=row.ref)),
    )
    before = dict(repo.records)
    for missing in ("marketplace:generate", "marketplace:download", "build:edit"):
        restricted = principal(subject="builder", actions=",".join(sorted(actions - {missing})),
                               scopes=scope.scope_ref)
        app.dependency_overrides[resolve_principal] = lambda: restricted
        for method, path, command in requests:
            response = client.request(method, prefix + path, json=command.model_dump(mode="json"),
                headers={"Idempotency-Key": "denied-" + missing + "-" + method + path})
            assert response.status_code == 403, (missing, path, response.text)
    restricted = principal(subject="builder", actions=",".join(sorted(actions - {"build:submit-ci"})),
                           scopes=scope.scope_ref)
    app.dependency_overrides[resolve_principal] = lambda: restricted
    method, path, command = requests[-1]
    assert client.request(method, prefix + path, json=command.model_dump(mode="json"),
        headers={"Idempotency-Key": "denied-source"}).status_code == 403
    assert repo.records == before
    allowed = principal(subject="builder", actions=",".join(sorted(actions)), scopes=scope.scope_ref)
    app.dependency_overrides[resolve_principal] = lambda: allowed
    method, path, command = requests[0]
    response = client.request(method, prefix + path, json=command.model_dump(mode="json"),
        headers={"Idempotency-Key": "allowed-builder"})
    assert response.status_code == 201, response.text
    assert response.json()["spec"]["project_name"] == "http_project"


def test_two_scopes_publish_generate_bind_and_certify_without_cross_application_lineage():
    service, repo, first_scope, publisher, reviewer, state, first_system = setup()
    second_scope = first_scope.model_copy(update={
        "ref": "environment-binding:second", "scope_ref": "application-environment:second",
        "application_ref": "application:second", "environment_policy_ref": "policy:second",
        "workspace_metadata": first_scope.workspace_metadata.model_copy(update={
            "scope_ref": "application-environment:second", "application_ref": "application:second",
        }),
    })
    service.onboarding.policies += (service.onboarding.policies[0].model_copy(update={
        "policy_ref": "policy:second", "application_ref": second_scope.application_ref,
        "scope_ref": second_scope.scope_ref,
    }),)
    repo.insert(second_scope.scope_ref, "binding", second_scope.ref, second_scope)
    second_index = ScopeBindingIndex(**header(binding_key(second_scope.application_ref, second_scope.environment), INDEX_SCOPE, "principal:controlled"),
        application_ref=second_scope.application_ref, environment=second_scope.environment,
        binding_scope_ref=second_scope.scope_ref, environment_binding_ref=second_scope.ref)
    repo.insert(INDEX_SCOPE, "binding-index", second_index.ref, second_index)
    old_profile = state.profiles[first_system.control_profile_ref]
    profile = old_profile.model_copy(update={"profile_id": "control:second", "scope_ref": second_scope.application_ref})
    state.profiles[profile.ref] = profile
    state.activations[second_scope.application_ref] = state.activations[first_scope.application_ref].model_copy(
        update={"profile_ref": profile.ref, "digest": profile.digest})
    second_system = first_system.model_copy(update={"system_ref": "system:second",
        "application_ref": second_scope.application_ref, "control_profile_ref": profile.ref, "control_profile_digest": profile.digest})
    state.systems[second_system.system_ref] = second_system
    state.configured_build_choices[second_scope.application_ref] = state.configured_build_choices[first_scope.application_ref]
    state.build_setups[second_system.system_ref] = state.build_setups[first_system.system_ref].model_copy(
        update={"system_ref": second_system.system_ref, "application_ref": second_scope.application_ref})
    for capability in ("gateway", "registry"):
        resource = state.configured_resources["resource:" + capability]
        replacement = resource.model_copy(update={"resource_ref": "resource:second:" + capability,
                                                   "application_ref": second_scope.application_ref})
        state.configured_resources[replacement.resource_ref] = replacement
    projects = []
    for index, (scope, system) in enumerate(((first_scope, first_system), (second_scope, second_system))):
        asset = approved(service, scope, publisher, reviewer, template_index=index)
        row = generated(service, scope, publisher, asset, system, key="scope-generate")
        row = service.bind_project(scope, publisher, "scope-bind", envelope(BindProject,
            {"source_revision": f"commit:scope-{index}", "source_digest": digest(f"scope-{index}".encode())},
            revision=row.revision, subject=row.ref), row.ref)
        detail = ci_detail(state, system, row.source_revision)
        job = SimpleNamespace(journey_ref=f"journey:scope-{index}")
        evidence_ref = f"evidence:scope-{index}"
        state.evidence[evidence_ref] = EvidenceProjection(evidence_ref=evidence_ref, journey_ref=job.journey_ref,
            category="Controlled exact source", outcome="passed", producer="controlled-ci", observed_at=datetime.now(UTC),
            attributes={"marketplace_lineage_digest": detail["marketplace_lineage_digest"], "source_digest": row.source_digest})
        candidate = SimpleNamespace(system_ref=system.system_ref, source_revision=row.source_revision,
            evidence_refs=(evidence_ref,), marketplace_lineage_snapshot=detail["marketplace_lineage_snapshot"])
        assert certify_lineage(state, job, detail, candidate) is candidate
        assert_candidate_eligible(state, candidate, system)
        projects.append(row)
    assert projects[0].bundle.bundle_digest != projects[1].bundle.bundle_digest
    with pytest.raises(HTTPException) as hidden:
        service.record(second_scope, "marketplace-generation", projects[0].ref, ProjectGeneration)
    assert hidden.value.status_code == 404


def marketplace_http_inventory(app):
    """Independent exhaustive route inventory: new declarations require new journeys."""
    return {(method.upper(), path) for path, operations in app.openapi()["paths"].items()
            if path.startswith("/v1/marketplace/") for method in operations
            if method.upper() in {"GET", "POST", "PATCH", "PUT", "DELETE"}}


def test_marketplace_complete_http_inventory_persists_every_positive_journey_and_denies_every_route():
    import copy
    import json
    from dataclasses import replace

    from starlette.routing import compile_path

    from aigp_console_api.marketplace import canonical

    service, repo, scope, publisher, reviewer, state, system = setup()
    publisher = replace(publisher, scope_refs=frozenset((scope.scope_ref,)))
    reviewer = replace(reviewer, scope_refs=frozenset((scope.scope_ref,)))
    app = FastAPI()
    register_marketplace_routes(app, service.onboarding, state)
    app.state.marketplace_service.verifier = ControlledVerifier()
    client = TestClient(app)
    prefix = f"/v1/marketplace/applications/{scope.application_ref}/environments/{scope.environment}"
    caller = {"principal": publisher}
    app.dependency_overrides[resolve_principal] = lambda: caller["principal"]
    touched, requests = set(), []

    def route_for(method, path):
        return next(template for verb, template in marketplace_http_inventory(app)
                    if method == verb and compile_path(template)[0].fullmatch(path.split("?", 1)[0]))

    def call(method, suffix, command=None, *, status=200, key="http-inventory"):
        path = prefix + suffix
        body = command.model_dump(mode="json") if command is not None else None
        response = client.request(method, path, json=body, headers={"Idempotency-Key": key})
        assert response.status_code == status, (method, suffix, response.text)
        route = route_for(method, path)
        touched.add((method, route))
        requests.append((method, suffix, command))
        if response.headers["content-type"] == "application/octet-stream":
            assert app.openapi()["paths"][route][method.lower()]["responses"]["200"]["content"] == {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}
            assert response.headers["x-aigp-artifact-digest"] == digest(response.content)
            assert int(response.headers["x-aigp-artifact-size"]) == len(response.content)
            assert response.headers["cache-control"] == "private, no-store"
            assert response.headers["content-disposition"] == 'attachment; filename="aigp-project.json"'
            return json.loads(response.content)
        assert response.headers["content-type"].startswith("application/json")
        return response.json()

    options = call("GET", "/options")
    assert options["verifier_configured"] and len(options["template_drafts"]) == 2
    assert options["publishing_actor_ref"] == actor(publisher)
    assert call("GET", "/assets")["items"] == []
    draft = options["template_drafts"][0]
    asset = call("POST", "/assets", envelope(PublishAsset, draft), status=201, key="http-publish")
    persisted = repo.get(scope.scope_ref, "marketplace-asset", asset["ref"], CatalogueVersion)
    assert asset == persisted.model_dump(mode="json") and asset["state"] == "draft"
    assert call("GET", "/assets/" + asset["ref"]) == asset
    downloaded = call("GET", "/assets/" + asset["ref"] + "/artifact")
    raw = downloaded["content"].encode()
    assert downloaded["artifact"] == asset["artifact"]
    assert raw == repo.get_artifact(scope.scope_ref, persisted.artifact)
    assert digest(raw) == draft["manifest"]["artifact"]["digest"]
    assert json.loads(raw) == draft["template"]
    submit = envelope(AssetTransition, {"state": "submitted", "reason": "HTTP owner review"},
                      revision=asset["revision"], subject=asset["ref"])
    asset = call("POST", "/assets/" + asset["ref"] + "/lifecycle", submit, key="http-submit")
    assert asset["state"] == "submitted"
    review = envelope(AssetTransition, {"state": "approved", "reason": "Independent controlled verifier"},
                      revision=asset["revision"], subject=asset["ref"])
    # Publisher/reviewer separation is enforced through the actual HTTP boundary.
    caller["principal"] = replace(publisher, actions=publisher.actions | frozenset(("marketplace:review",)))
    denied = client.post(prefix + "/assets/" + asset["ref"] + "/lifecycle", json=review.model_dump(mode="json"),
                         headers={"Idempotency-Key": "http-self-review"})
    assert denied.status_code == 403 and "cannot review its own" in denied.text
    caller["principal"] = reviewer
    asset = call("POST", "/assets/" + asset["ref"] + "/lifecycle", review, key="http-review")
    assert asset["state"] == "approved" and asset["reviewed_by_ref"] == actor(reviewer)
    assert asset["verification"]["validation_scope"] == "controlled"
    caller["principal"] = publisher
    listed = call("GET", "/assets?state=approved&limit=1")
    assert [row["ref"] for row in listed["items"]] == [asset["ref"]]
    command = envelope(GenerateProject, {"asset_version_ref": asset["ref"], "project_name": "http_application",
        "system_ref": system.system_ref, "adapter_ref": "adapter:aigp-callable@1"})
    project = call("POST", "/generations", command, status=201, key="http-generate")
    row = repo.get(scope.scope_ref, "marketplace-generation", project["ref"], ProjectGeneration)
    assert project == row.model_dump(mode="json")
    assert project["bundle"]["asset_lock"][0]["manifest_digest"] == asset["manifest_digest"]
    assert call("GET", "/generations/" + project["ref"]) == project
    summaries = call("GET", "/generations")
    assert summaries["items"][0]["ref"] == project["ref"]
    assert summaries["items"][0]["bundle_digest"] == project["bundle"]["bundle_digest"]
    original_download = call("GET", "/generations/" + project["ref"] + "/artifact")
    assert original_download["files"] == project["bundle"]["files"]
    assert original_download["file_digests"] == project["bundle"]["file_digests"]
    files = [TemplateFile(path=file["path"], content=file["content"] + "\n# HTTP application edit\n"
                          if file["path"] == "application.py" else file["content"])
             for file in project["bundle"]["files"]]
    edited = call("PATCH", "/generations/" + project["ref"], envelope(EditProject, {"files": files},
        revision=project["revision"], subject=project["ref"]), key="http-edit")
    row = repo.get(scope.scope_ref, "marketplace-generation", project["ref"], ProjectGeneration)
    assert edited == row.model_dump(mode="json") and edited["revision"] == project["revision"] + 1
    edited_download = call("GET", "/generations/" + project["ref"] + "/artifact")
    assert edited_download["files"] == edited["edited_files"] != original_download["files"]
    assert edited_download["file_digests"] == edited["edited_file_digests"]
    assert edited_download["edited_digest"] == edited["edited_digest"]
    assert digest(canonical(edited_download["file_digests"])) == edited["edited_digest"]
    bound = call("POST", "/generations/" + project["ref"] + "/source", envelope(BindProject,
        {"source_revision": "commit:http-application", "source_digest": digest(b"http-application-source")},
        revision=edited["revision"], subject=project["ref"]), key="http-source")
    row = repo.get(scope.scope_ref, "marketplace-generation", project["ref"], ProjectGeneration)
    assert bound == row.model_dump(mode="json") and bound["source_revision"] == "commit:http-application"
    assert ci_detail(state, system, bound["source_revision"])["marketplace_lineage_snapshot"]["edited_digest"] == edited["edited_digest"]
    upgrade = call("GET", "/generations/" + project["ref"] + "/upgrade?asset_version_ref=" + asset["ref"])
    assert upgrade["from_generation_ref"] == project["ref"] and upgrade["to_asset_version_ref"] == asset["ref"]
    assert upgrade["requires_generation_and_ci"] is True and upgrade["affects_running_workloads"] is False
    assert touched == marketplace_http_inventory(app), marketplace_http_inventory(app) - touched

    # Every transport command above is valid. Missing action and exact-scope
    # callers must be rejected before owner state or artifacts can be accessed.
    before = copy.deepcopy(repo.records)
    for denied_principal in (principal(actions="fleet:read", scopes=scope.scope_ref),
                             replace(publisher, scope_refs=frozenset(("application-environment:foreign",)), actions=frozenset(("*",)))):
        caller["principal"] = denied_principal
        denied_routes = set()
        for index, (method, suffix, command) in enumerate(requests):
            path = prefix + suffix
            response = client.request(method, path,
                json=command.model_dump(mode="json") if command is not None else None,
                headers={"Idempotency-Key": f"http-denied-{index}"})
            assert response.status_code == 403, (method, suffix, response.text)
            assert "HTTP application edit" not in response.text and "http-application-source" not in response.text
            denied_routes.add((method, route_for(method, path)))
        assert denied_routes == marketplace_http_inventory(app)
        assert repo.records == before
