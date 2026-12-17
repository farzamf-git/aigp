"""Real local owner signatures and closed native-shaped protected inventory."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_maintenance_routes import HttpFixture
from apps.console.api.tests.test_native_maintenance_owner import NativeMaintenanceFixture
from apps.console.api.tests.test_onboarding_coordination import (
    AUTHORIZE_ACTION,
    SCOPE,
    assert_original_unchanged,
    envelope,
    principal,
)
from apps.console.api.tests.test_quiescent_participant_maintenance import install_protected
from aigp_console_api.onboarding import maintenance_routes as routes
from aigp_console_api.onboarding.coordination import TARGET_SCOPE
from aigp_console_api.onboarding.coordination_maintenance import (
    MaintenanceHold,
    MaintenanceOwnerVerification,
)
from aigp_console_api.onboarding.maintenance_review_contracts import (
    MaintenanceClassification,
    MaintenanceReview,
)
from aigp_console_api.onboarding_contracts import TargetFence, canonical_bytes, content_digest
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.coordination_maintenance_owner import (
    ApprovedNativeMaintenancePolicy,
    ApprovedProtectedMaintenanceParticipant,
)


def configure_protected(f):
    """Install an explicitly finite owner policy; no native selectors invented."""
    s = f.scenario
    protected = install_protected(s)
    selected = ApprovedProtectedMaintenanceParticipant(
        acceptance_binding=protected.acceptance_binding,
        legacy_scope_ref=protected.legacy.legacy_scope_ref,
        legacy_operation_ref=protected.legacy.operation_ref,
        legacy_effect_ref=protected.legacy.effect_ref,
        legacy_source_digest=protected.legacy_source_digest,
        legacy_source_artifact=protected.legacy_source_artifact,
        legacy_payload_digest=protected.legacy.payload_artifact.digest,
    )
    f.policy = ApprovedNativeMaintenancePolicy.model_validate({
        **f.policy.model_dump(), "protected_participants": (selected,),
    })
    f.port.policy = f.policy
    f.approved = ApprovedApplicationAdapter.model_validate({
        **f.approved.model_dump(), "maintenance_policies": (f.policy,),
    })
    f.after = ApprovedApplicationAdapter.model_validate({
        **f.after.model_dump(), "maintenance_policies": (f.policy,),
    })
    f.entry["approved"] = f.approved
    f.maintenance_manifest = f.maintenance_manifest.model_copy(update={
        "before_configuration_digest": content_digest(f.approved),
        "expected_configuration_digest": content_digest(f.after),
    })
    f.classification = MaintenanceClassification.model_validate({
        **f.classification.model_dump(),
        "protected_participants": (protected,),
        "before_configuration_digest": content_digest(f.approved),
        "expected_configuration_digest": content_digest(f.after),
        "manifest_digest": content_digest(f.maintenance_manifest),
    })
    f.port.classification_artifact = f.packet("classification", f.classification)
    return protected


def prepare_protected_release(f):
    f.prepare_release(changes={
        "protected_inventory_digest": content_digest(f.classification.protected_participants),
        "protected_records_preserved": True,
    })


def test_real_signed_owner_proof_allows_only_exact_quiescent_protected_participant():
    f = NativeMaintenanceFixture()
    protected = configure_protected(f)
    before = deepcopy(f.scenario.repository.records)
    hold = f.acquire()
    assert hold.permit.protected_participants == (protected,)
    prepare_protected_release(f)
    release = f.maintenance.release(f.scenario.binding, hold.ref)
    assert release.verification.protected_records_preserved is True
    for key, data in before.items():
        assert f.scenario.repository.records[key] == data
    fence = f.scenario.repository.get(
        TARGET_SCOPE, "target", protected.legacy.legacy_fence_ref, TargetFence)
    assert fence.unresolved and fence.operation_ref == protected.legacy.operation_ref
    assert_original_unchanged(f.scenario)
    assert {name for name, _ in f.native.calls} <= {
        "get_function_configuration", "get_gateway", "describe_user_pool_client", "get_item",
    }


def test_omitted_protected_policy_and_release_fields_preserve_existing_wire_digests():
    f = NativeMaintenanceFixture()
    values = f.policy.model_dump(mode="json")
    assert "protected_participants" not in values
    assert canonical_bytes(ApprovedNativeMaintenancePolicy.model_validate({
        **values, "protected_participants": (),
    })) == canonical_bytes(values)
    f.acquire()
    f.prepare_release()
    proof = f.release_proof.model_dump(mode="json")
    assert "protected_inventory_digest" not in proof and "protected_records_preserved" not in proof
    assert canonical_bytes(MaintenanceOwnerVerification.model_validate({
        **proof, "protected_inventory_digest": None, "protected_records_preserved": None,
    })) == canonical_bytes(proof)


@pytest.mark.parametrize("field,value", [
    ("legacy_operation_ref", "operation:foreign"),
    ("legacy_effect_ref", "effect:foreign"),
    ("legacy_source_digest", "sha256:" + "f" * 64),
    ("legacy_payload_digest", "sha256:" + "f" * 64),
])
def test_owner_signature_cannot_override_deployment_approved_protected_selectors(field, value):
    f = NativeMaintenanceFixture()
    configure_protected(f)
    policy = f.policy.model_dump()
    protected = policy["protected_participants"][0]
    protected[field] = value
    f.policy = ApprovedNativeMaintenancePolicy.model_validate(policy)
    f.port.policy = f.policy
    f.port.classification_artifact = f.packet("classification", f.classification)
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not f.native.calls


def test_unapproved_protected_participant_is_denied_even_with_trusted_owner_signature():
    f = NativeMaintenanceFixture()
    configure_protected(f)
    f.policy = ApprovedNativeMaintenancePolicy.model_validate({
        **f.policy.model_dump(), "protected_participants": (),
    })
    f.port.policy = f.policy
    f.port.classification_artifact = f.packet("classification", f.classification)
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not f.native.calls


@pytest.mark.parametrize("flag", [
    "classification_verified", "dispatch_excluded", "financial_obligations_preserved",
])
def test_signed_missing_classification_or_quiescence_cannot_enter_native_maintenance(flag):
    f = NativeMaintenanceFixture()
    protected = configure_protected(f)
    f.classification = f.classification.model_copy(update={
        "protected_participants": (protected.model_copy(update={flag: False}),),
    })
    f.port.classification_artifact = f.packet("classification", f.classification)
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not f.native.calls


@pytest.mark.parametrize("field,value", [
    ("protected_inventory_digest", None),
    ("protected_inventory_digest", "sha256:" + "f" * 64),
    ("protected_records_preserved", False),
])
def test_signed_release_must_independently_preserve_exact_protected_inventory(field, value):
    f = NativeMaintenanceFixture()
    configure_protected(f)
    f.acquire()
    prepare_protected_release(f)
    f.release_proof = f.release_proof.model_copy(update={field: value})
    f.port.release_artifact = f.packet("release", f.release_proof)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.maintenance.release(f.scenario.binding, f.hold.ref)
    assert error.value.status_code == 503
    assert f.scenario.repository.records == before


def test_foreign_shared_resource_protected_policy_fails_closed_before_native_clients():
    f = NativeMaintenanceFixture()
    configure_protected(f)
    values = f.policy.model_dump()
    values["protected_participants"][0]["acceptance_binding"]["shared_resource_ref"] = "resource:foreign"
    with pytest.raises(ValidationError):
        ApprovedNativeMaintenancePolicy.model_validate(values)
    assert not f.native.calls


def test_current_owner_revocation_denies_protected_original_source_reads():
    f = NativeMaintenanceFixture()
    configure_protected(f)
    f.actor_current = False
    calls = []
    previous = f.scenario.repository.get

    def get(scope, kind, ref, model):
        calls.append((scope, kind, ref))
        return previous(scope, kind, ref, model)

    f.scenario.repository.get = get
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not any(ref == "plan:protected" for _, _, ref in calls)
    assert not f.native.calls


def test_real_http_owner_review_hold_release_preserves_unresolved_fence_and_idempotency(monkeypatch):
    h = HttpFixture(monkeypatch)
    f = h.native
    protected = configure_protected(f)
    h.review_command = envelope(routes.NativeMaintenanceReviewPayload, {
        **h.review_command.payload.model_dump(), "manifest": f.maintenance_manifest,
        "classification_artifact": f.port.classification_artifact,
    })
    before = deepcopy(f.scenario.repository.records)
    reviewed = h.review()
    assert h.post("/reviews", h.review_command, "http-review").json() == reviewed.json()
    acquired = h.post("/holds", h.acquire_command(), "http-protected-acquire")
    assert acquired.status_code == 201, acquired.text
    f.hold = MaintenanceHold.model_validate(acquired.json())
    assert h.post("/holds", h.acquire_command(), "http-protected-acquire").json() == acquired.json()
    prepare_protected_release(f)
    release_command = h.release_command()
    response = h.post("/releases", release_command, "http-protected-release")
    assert response.status_code == 201, response.text
    assert h.post("/releases", release_command, "http-protected-release").json() == response.json()
    for key, value in before.items():
        assert f.scenario.repository.records[key] == value
    fence = f.scenario.repository.get(
        TARGET_SCOPE, "target", protected.legacy.legacy_fence_ref, TargetFence)
    assert fence.unresolved and fence.epoch == protected.legacy.legacy_epoch


def test_current_idp_missing_protected_scope_fails_before_owner_port_construction(monkeypatch):
    h = HttpFixture(monkeypatch)
    f = h.native
    configure_protected(f)
    values = f.policy.model_dump()
    selected = values["protected_participants"][0]
    denied_scope = "application-environment:unassigned-protected"
    selected["legacy_scope_ref"] = denied_scope
    selected["acceptance_binding"]["scope_ref"] = denied_scope
    f.policy = ApprovedNativeMaintenancePolicy.model_validate(values)
    f.entry["approved"] = ApprovedApplicationAdapter.model_validate({
        **f.approved.model_dump(), "maintenance_policies": (f.policy,),
    })
    before = dict(f.scenario.repository.records)
    response = h.post("/reviews", h.review_command, "denied-protected-scope")
    assert response.status_code == 403, response.text
    assert not h.constructed and not f.native.calls
    assert f.scenario.repository.records == before


def test_get_review_requires_protected_read_before_any_old_scope_io(monkeypatch):
    h = HttpFixture(monkeypatch)
    configure_protected(h.native)
    f = h.native
    h.review_command = envelope(routes.NativeMaintenanceReviewPayload, {
        **h.review_command.payload.model_dump(), "manifest": f.maintenance_manifest,
        "classification_artifact": f.port.classification_artifact,
    })
    reviewed = h.review()
    review = MaintenanceReview.model_validate(reviewed.json())
    # Store a closed read-scope sidecar containing a foreign protected subject.
    # Its exact digest is checked only after both read authorizations.
    value = review.owner_evidence.protected_participants[0]
    foreign = value.acceptance_binding.model_copy(update={
        "scope_ref": "application-environment:denied-protected"})
    protected = value.model_copy(update={
        "acceptance_binding": foreign, "legacy": value.legacy.model_copy(update={
            "legacy_scope_ref": foreign.scope_ref, "legacy_target_identity": foreign.identity}),
    })
    proof = review.owner_evidence.model_copy(update={
        "protected_participants": (protected,),
        "participating_bindings": (foreign,),
        "inventory_digest": content_digest((foreign,)),
    })
    changed_review = review.model_copy(update={"owner_evidence": proof})
    changed_review = changed_review.model_copy(update={
        "review_digest": content_digest(changed_review.content())})
    f.scenario.repository.records[(SCOPE, "coordination-maintenance-review", review.ref)] = (
        canonical_bytes(changed_review))
    calls = []
    get = f.scenario.repository.get
    artifact = f.scenario.repository.get_artifact
    f.scenario.repository.get = lambda scope, kind, ref, model: (
        calls.append((scope, kind)) or get(scope, kind, ref, model))
    f.scenario.repository.get_artifact = lambda scope, ref: (
        calls.append((scope, "artifact")) or artifact(scope, ref))
    h.request_user = replace(principal(("onboarding:read",)), identity=h.owner.identity)
    response = h.client.get(h.prefix + "/reviews/" + quote(review.ref, safe=""))
    assert response.status_code == 403, response.text
    assert not any(scope == foreign.scope_ref for scope, _ in calls)


def test_protected_policy_scope_checks_use_fresh_current_principal():
    # The current IdP reply lacks the protected read even if the original JWT
    # held it; the finite owner action cannot elevate the missing read.
    f = NativeMaintenanceFixture()
    configure_protected(f)
    selected = f.policy.protected_participants[0]
    foreign = selected.acceptance_binding.model_copy(update={
        "scope_ref": "application-environment:protected-extra"})
    f.policy = f.policy.model_copy(update={
        "protected_participants": (selected.model_copy(update={
            "acceptance_binding": foreign, "legacy_scope_ref": foreign.scope_ref}),),
    })
    f.entry["approved"] = ApprovedApplicationAdapter.model_validate({
        **f.approved.model_dump(), "maintenance_policies": (f.policy,),
    })
    current = principal(("onboarding:read", AUTHORIZE_ACTION))
    current = replace(current, identity=current.identity.model_copy(update={
        "expires_at": datetime.now(UTC) + timedelta(minutes=5)}))
    f.scenario.service.application_adapter_composition = f.composition
    f.scenario.service.authority = SimpleNamespace(principal_resolver=lambda _: current)
    with pytest.raises(HTTPException) as error:
        routes.native_owner_port(f.scenario.service, f.scenario.binding, current, f.policy.policy_ref)
    assert error.value.status_code == 403
