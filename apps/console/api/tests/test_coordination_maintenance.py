"""Controlled reciprocal hold races; no provider writes or native acceptance."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_onboarding_coordination import (
    CONFIGURATION,
    SCOPE,
    SOURCE,
    Scenario,
    assert_original_unchanged,
    envelope,
)
from aigp_console_api.onboarding import service as service_module
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationBinding,
    CoordinationMaintenanceManifest,
)
from aigp_console_api.onboarding.coordination_maintenance import (
    HOLD_KIND,
    RELEASE_KIND,
    STATUS_KIND,
    CoordinationMaintenanceService,
    MaintenanceHoldStatus,
    MaintenanceOwnerVerification,
    MaintenancePermit,
)
from aigp_console_api.onboarding.maintenance_review import (
    MAINTENANCE_REVIEW_KIND,
    MaintenanceReviewService,
)
from aigp_console_api.onboarding.maintenance_review_contracts import (
    MaintenanceClassification,
    MaintenanceReviewPayload,
)
from aigp_console_api.onboarding.service import header
from aigp_console_api.onboarding_contracts import (
    TargetFence,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write


class Owner:
    def __init__(self, scenario, clock):
        self.scenario, self.clock = scenario, clock
        self.permit_changes = {}
        self.proof_changes = {}
        self.during_approve = None
        self.during_verify = None

    def approve(self, binding, review, manifest):
        now = self.clock()
        participants = (
            self.scenario.acceptance,
            CoordinationBinding.model_validate({
                **self.scenario.acceptance.model_dump(),
                "application_ref": "application:second",
                "environment": "environment:validation",
                "scope_ref": "application-environment:second-validation",
                "workload_client_ref": "workload-client:second",
            }),
        )
        values = dict(
            scope_ref=SCOPE, owner_ref=review.owner_evidence.owner_ref,
            owner_grant_ref="owner-grant:maintenance",
            infrastructure_binding=manifest.infrastructure_binding,
            manifest_digest=content_digest(manifest),
            legacy_snapshot_digest=review.legacy.digest,
            participating_bindings=participants, inventory_digest=content_digest(participants),
            inventory_complete=True, owner_authority_current=True,
            participating_writers_excluded=True, source_digest=SOURCE,
            current_configuration_digest=CONFIGURATION,
            evidence_artifact=self.scenario.owner_artifact,
            read_set=review.owner_evidence.read_set,
            not_before=now, expires_at=now + timedelta(minutes=2),
        )
        values.update(self.permit_changes)
        result = MaintenancePermit(**values)
        if self.during_approve:
            self.during_approve()
        return result

    def verify(self, binding, review, hold, status, fence):
        now = self.clock()
        values = dict(
            scope_ref=SCOPE, hold_ref=hold.ref, hold_digest=hold.hold_digest,
            hold_status_revision=status.revision, infrastructure_fence_revision=fence.revision,
            manifest_digest=content_digest(hold.manifest),
            legacy_snapshot_digest=review.legacy.digest,
            inventory_digest=hold.permit.inventory_digest,
            infrastructure_binding=hold.manifest.infrastructure_binding,
            owner_ref=hold.permit.owner_ref, owner_grant_ref="owner-grant:fresh-release",
            source_digest=SOURCE,
            configuration_digest=hold.manifest.expected_configuration_digest,
            invariant_digest=hold.manifest.invariant_digest,
            provider_readback_verified=True, owner_authority_current=True,
            participating_writers_excluded=True, legacy_records_preserved=True,
            financial_obligations_preserved=True, evidence_artifact=self.scenario.owner_artifact,
            read_set=review.owner_evidence.read_set, observed_at=now,
            expires_at=now + timedelta(minutes=1), not_before=now,
            permission_expires_at=now + timedelta(minutes=2),
        )
        values.update(self.proof_changes)
        result = MaintenanceOwnerVerification(**values)
        if self.during_verify:
            self.during_verify()
        return result


class Fixture:
    def __init__(self):
        self.scenario = Scenario()
        self.review = self.scenario.review()
        self.now = datetime.now(UTC)
        self.clock = lambda: self.now
        self.manifest = CoordinationMaintenanceManifest(
            infrastructure_binding=self.review.owner_evidence.infrastructure_binding,
            legacy_snapshot_digest=self.review.legacy.digest,
            manifest_artifact=self.scenario.artifact("maintenance", {"changes": "bounded"}),
            resource_refs=(self.review.legacy.legacy_target_identity,),
            permitted_operation_codes=("update-receiver",),
            changed_field_paths=("/interceptorConfigurations",),
            before_configuration_digest=CONFIGURATION,
            expected_configuration_digest="sha256:" + "3" * 64,
            invariant_digest=content_digest({"unknown_ceiling": "0.160005"}),
        )
        self.owner = Owner(self.scenario, self.clock)
        self.service = CoordinationMaintenanceService(
            self.scenario.coordination, owner_port=self.owner, clock=self.clock)
        self.infra_ref = target_fence_ref(self.manifest.infrastructure_binding.identity)
        self.acceptance_ref = target_fence_ref(self.scenario.acceptance.identity)

    def acquire(self):
        return self.service.acquire(self.scenario.binding, self.review.ref, self.manifest)

    def active_acceptance(self):
        return TargetFence(
            **header(self.acceptance_ref, TARGET_SCOPE, "service:controlled"),
            target_binding_ref="target:controlled-production", epoch=1,
            operation_ref="operation:new", effect_ref="effect:new", unresolved=True,
        )

    def acceptance_actions(self):
        return (
            Check(TARGET_SCOPE, "target", self.infra_ref),
            Write(TARGET_SCOPE, "target", self.acceptance_ref, self.active_acceptance()),
        )

    def infra(self):
        return self.scenario.repository.get(TARGET_SCOPE, "target", self.infra_ref, TargetFence)


def test_complete_two_application_inventory_is_atomic_and_legacy_unknown_is_preserved():
    f = Fixture()
    hold = f.acquire()
    assert len(hold.permit.participating_bindings) == 2
    assert hold.permit.inventory_digest == content_digest(hold.permit.participating_bindings)
    assert hold.participant_fences == (None, None)
    assert hold.hold_digest == content_digest(hold.content())
    assert f.infra().unresolved and f.infra().operation_ref == hold.ref
    assert_original_unchanged(f.scenario)
    with pytest.raises(HTTPException):
        f.scenario.repository.transaction(f.acceptance_actions())
    assert f.scenario.repository.get(
        TARGET_SCOPE, "target", f.acceptance_ref, TargetFence) is None
    assert_original_unchanged(f.scenario)


def test_missing_installed_owner_cannot_acquire_a_hold():
    f = Fixture()
    f.service.owner_port = None
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.acquire()
    assert error.value.status_code == 503
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("field,value", [
    ("inventory_complete", False), ("owner_authority_current", False),
    ("participating_writers_excluded", False), ("manifest_digest", SOURCE),
    ("source_digest", CONFIGURATION), ("current_configuration_digest", SOURCE),
    ("legacy_snapshot_digest", SOURCE), ("scope_ref", "application-environment:foreign"),
    ("owner_ref", "owner:foreign"),
])
def test_ineligible_owner_permission_cannot_write_any_hold(field, value):
    f = Fixture()
    f.owner.permit_changes[field] = value
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("field,value", [
    ("before_configuration_digest", SOURCE), ("legacy_snapshot_digest", CONFIGURATION),
    ("infrastructure_binding", CoordinationBinding(
        domain="shared-infrastructure", security_domain_ref="security-domain:local",
        shared_resource_ref="resource:foreign")),
])
def test_manifest_cannot_rebind_reviewed_scope_or_before_state(field, value):
    f = Fixture()
    f.manifest = f.manifest.model_copy(update={field: value})
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["domain", "resource", "security", "duplicate", "omitted", "digest"])
def test_owner_inventory_requires_exact_unique_resource_domain_and_digest(change):
    f = Fixture()
    valid = f.owner.approve(f.scenario.binding, f.review, f.manifest)
    values = valid.model_dump()
    entries = list(valid.participating_bindings)
    if change == "duplicate":
        entries.append(entries[0])
    elif change == "omitted":
        entries = [entries[1]]
    elif change != "digest":
        update = {
            "domain": {"domain": "shared-infrastructure"},
            "resource": {"shared_resource_ref": "resource:other"},
            "security": {"security_domain_ref": "security-domain:other"},
        }[change]
        entries[1] = entries[1].model_copy(update=update)
    values.update(participating_bindings=tuple(entries),
                  inventory_digest=SOURCE if change == "digest" else content_digest(entries))
    f.owner.permit_changes.update(values)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.scenario.repository.records == before


def test_existing_unresolved_acceptance_prevents_maintenance_acquisition():
    f = Fixture()
    f.scenario.repository.transaction(f.acceptance_actions())
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.scenario.repository.records == before
    assert f.infra() is None


def test_acceptance_claim_after_owner_read_wins_and_entire_hold_cas_rolls_back():
    f = Fixture()
    original = f.scenario.repository.transaction
    fired = False

    def transaction(actions):
        nonlocal fired
        if not fired and any(isinstance(value, Write) and value.kind == HOLD_KIND for value in actions):
            fired = True
            original(f.acceptance_actions())
        return original(actions)

    f.scenario.repository.transaction = transaction
    with pytest.raises(HTTPException) as error:
        f.acquire()
    assert error.value.status_code == 409
    assert f.infra() is None
    assert not any(key[1] in {HOLD_KIND, STATUS_KIND} for key in f.scenario.repository.records)
    assert_original_unchanged(f.scenario)


def test_maintenance_claim_invalidates_prepared_acceptance_absence_check():
    f = Fixture()
    prepared = f.acceptance_actions()
    f.acquire()
    with pytest.raises(HTTPException) as error:
        f.scenario.repository.transaction(prepared)
    assert error.value.status_code == 409
    assert f.scenario.repository.get(TARGET_SCOPE, "target", f.acceptance_ref, TargetFence) is None
    assert_original_unchanged(f.scenario)


def test_concurrent_acceptance_and_maintenance_have_exactly_one_winner():
    f = Fixture()
    original = f.scenario.repository.transaction
    barrier = Barrier(2)

    def transaction(actions):
        if any(isinstance(value, Write) and value.kind == "target"
               and value.ref in {f.infra_ref, f.acceptance_ref} for value in actions):
            barrier.wait(timeout=5)
        return original(actions)

    f.scenario.repository.transaction = transaction

    def claim(index):
        try:
            f.acquire() if index == 0 else f.scenario.repository.transaction(f.acceptance_actions())
            return index
        except HTTPException as error:
            assert error.status_code == 409
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, (0, 1)))
    assert sum(result is not None for result in results) == 1
    assert (f.infra() is None) != (
        f.scenario.repository.get(TARGET_SCOPE, "target", f.acceptance_ref, TargetFence) is None)
    assert_original_unchanged(f.scenario)


def test_grant_expiry_during_owner_read_cannot_acquire_even_with_unchanged_revisions():
    f = Fixture()
    f.owner.during_approve = lambda: setattr(f, "now", f.now + timedelta(minutes=3))
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.acquire()
    assert error.value.detail["code"] == "maintenance_permission_expired"
    assert f.scenario.repository.records == before


def test_expiry_never_automatically_releases_but_fresh_independent_permission_can():
    f = Fixture()
    hold = f.acquire()
    f.now += timedelta(hours=1)
    assert f.infra().unresolved
    f.owner.verify = None
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.service.release(f.scenario.binding, hold.ref)
    assert f.scenario.repository.records == before
    f.owner.verify = Owner(f.scenario, f.clock).verify
    result = f.service.release(f.scenario.binding, hold.ref)
    assert result.verification.owner_grant_ref != hold.permit.owner_grant_ref
    assert not f.infra().unresolved and f.infra().operation_ref is None
    assert f.scenario.repository.get(
        SCOPE, HOLD_KIND, hold.ref, type(hold)) == hold
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("field,value", [
    ("manifest_digest", SOURCE), ("legacy_snapshot_digest", SOURCE),
    ("inventory_digest", SOURCE), ("hold_digest", SOURCE),
    ("hold_ref", "coordination-maintenance-hold:foreign"),
    ("hold_status_revision", 2), ("infrastructure_fence_revision", 2),
    ("configuration_digest", SOURCE), ("invariant_digest", SOURCE),
    ("provider_readback_verified", False), ("owner_authority_current", False),
    ("participating_writers_excluded", False), ("legacy_records_preserved", False),
    ("financial_obligations_preserved", False), ("owner_ref", "owner:foreign"),
])
def test_release_rejects_foreign_or_unverified_provider_proof_without_state_change(field, value):
    f = Fixture()
    hold = f.acquire()
    f.owner.proof_changes[field] = value
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.service.release(f.scenario.binding, hold.ref)
    assert f.scenario.repository.records == before
    assert f.infra().unresolved


def test_permission_expiry_during_release_readback_retains_hold():
    f = Fixture()
    hold = f.acquire()
    f.owner.during_verify = lambda: setattr(f, "now", f.now + timedelta(minutes=3))
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.service.release(f.scenario.binding, hold.ref)
    assert error.value.detail["code"] == "maintenance_permission_expired"
    assert f.scenario.repository.records == before
    assert f.infra().unresolved


def test_concurrent_legacy_revision_change_denies_release_and_preserves_liability():
    f = Fixture()
    hold = f.acquire()
    old = f.scenario.old_fence
    f.owner.during_verify = lambda: f.scenario.repository.replace(
        TARGET_SCOPE, "target", old.ref, changed(old, "actor:controlled"), old.revision)
    with pytest.raises(HTTPException):
        f.service.release(f.scenario.binding, hold.ref)
    assert f.infra().unresolved
    assert f.scenario.repository.get(TARGET_SCOPE, "target", old.ref, TargetFence).unresolved


def test_release_cas_rejects_hold_status_change_after_current_verification():
    f = Fixture()
    hold = f.acquire()
    original = f.scenario.repository.transaction

    def transaction(actions):
        if any(isinstance(value, Write) and value.kind == RELEASE_KIND for value in actions):
            ref = f.service._status_ref(hold.ref)
            status = f.scenario.repository.get(SCOPE, STATUS_KIND, ref, MaintenanceHoldStatus)
            original((Write(SCOPE, STATUS_KIND, ref, changed(status, "actor:controlled"),
                            status.revision),))
        return original(actions)

    f.scenario.repository.transaction = transaction
    with pytest.raises(HTTPException) as error:
        f.service.release(f.scenario.binding, hold.ref)
    assert error.value.status_code == 409
    assert f.infra().unresolved
    assert not any(key[1] == RELEASE_KIND for key in f.scenario.repository.records)
    assert_original_unchanged(f.scenario)


def test_successful_release_is_exact_and_cannot_be_reused():
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    status = f.scenario.repository.get(
        SCOPE, STATUS_KIND, f.service._status_ref(hold.ref), MaintenanceHoldStatus)
    assert status.state == "released" and status.release_ref == release.ref
    assert f.infra().revision == 2 and f.infra().epoch == 1
    assert f.infra().effect_ref is None and not f.infra().unresolved
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.service.release(f.scenario.binding, hold.ref)
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_closed_proof_models_reject_browser_fields_and_boolean_coercion():
    f = Fixture()
    permit = f.owner.approve(f.scenario.binding, f.review, f.manifest)
    for extra in ({"arbitrary_endpoint": "https://invalid"}, {"inventory_complete": "true"}):
        with pytest.raises(ValidationError):
            MaintenancePermit.model_validate({**permit.model_dump(), **extra})


def test_preconstructed_owner_model_cannot_bypass_strict_boolean_or_permission_window():
    for change in (
        {"inventory_complete": "true"},
        {"expires_at": datetime.now(UTC) + timedelta(hours=1)},
    ):
        f = Fixture()
        result = f.owner.approve(f.scenario.binding, f.review, f.manifest).model_copy(update=change)
        f.owner.approve = lambda *args: result
        before = dict(f.scenario.repository.records)
        with pytest.raises(HTTPException):
            f.acquire()
        assert f.scenario.repository.records == before


def test_preconstructed_release_model_cannot_bypass_strict_native_proof_boolean():
    f = Fixture()
    hold = f.acquire()
    status = f.scenario.repository.get(
        SCOPE, STATUS_KIND, f.service._status_ref(hold.ref), MaintenanceHoldStatus)
    proof = f.owner.verify(f.scenario.binding, f.review, hold, status, f.infra())
    f.owner.verify = lambda *args: proof.model_copy(update={"provider_readback_verified": "true"})
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.service.release(f.scenario.binding, hold.ref)
    assert f.scenario.repository.records == before


def test_preconstructed_manifest_cannot_bypass_resource_uniqueness():
    f = Fixture()
    f.manifest = f.manifest.model_copy(update={
        "resource_refs": (f.manifest.resource_refs[0], f.manifest.resource_refs[0]),
    })
    before = dict(f.scenario.repository.records)
    with pytest.raises(ValidationError):
        f.acquire()
    assert f.scenario.repository.records == before


def receipt(f, release, **changes):
    values = dict(
        expected_inventory_digest=release.verification.inventory_digest,
        expected_source_digest=release.verification.source_digest,
        expected_configuration_digest=release.verification.configuration_digest,
        expected_invariant_digest=release.verification.invariant_digest,
        expected_infrastructure_binding=release.verification.infrastructure_binding,
        expected_legacy_snapshot_digest=release.verification.legacy_snapshot_digest,
    )
    values.update(changes)
    return f.service.verified_receipt(f.scenario.binding, release.ref, **values)


def test_owner_resolves_actual_released_receipt_and_current_idle_epoch():
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    assert receipt(f, release) == (release, f.infra())
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("field", [
    "expected_inventory_digest", "expected_source_digest", "expected_configuration_digest",
    "expected_invariant_digest", "expected_legacy_snapshot_digest",
])
def test_signed_reference_cannot_substitute_a_wrong_actual_maintenance_proof(field):
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    with pytest.raises(HTTPException):
        receipt(f, release, **{field: "sha256:" + "e" * 64})
    assert_original_unchanged(f.scenario)


def test_past_release_remains_evidence_without_renewing_any_permission_or_record():
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    before = dict(f.scenario.repository.records)
    f.now += timedelta(hours=1)
    assert f.now > hold.permit.expires_at
    assert f.now > release.verification.expires_at
    assert f.now > release.verification.permission_expires_at
    assert receipt(f, release) == (release, f.infra())
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("boundary", [
    "before-observation", "at-verification-expiry",
    "before-permission", "at-permission-expiry", "future-release",
])
def test_receipt_requires_release_inside_both_original_windows_and_not_in_future(boundary):
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    proof = release.verification
    if boundary == "before-observation":
        release = release.model_copy(update={
            "created_at": proof.observed_at - timedelta(microseconds=1)})
    elif boundary == "at-verification-expiry":
        release = release.model_copy(update={
            "created_at": proof.expires_at, "updated_at": proof.expires_at})
        f.now = proof.expires_at + timedelta(seconds=1)
    elif boundary == "before-permission":
        proof = proof.model_copy(update={"not_before": release.created_at + timedelta(seconds=1)})
        release = release.model_copy(update={"verification": proof})
    elif boundary == "at-permission-expiry":
        proof = proof.model_copy(update={
            "not_before": release.created_at - timedelta(seconds=30),
            "permission_expires_at": release.created_at})
        release = release.model_copy(update={"verification": proof})
    else:
        f.now = release.created_at - timedelta(microseconds=1)
    f.scenario.repository.records[(SCOPE, RELEASE_KIND, release.ref)] = canonical_bytes(release)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        receipt(f, release)
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_new_infrastructure_epoch_invalidates_even_a_valid_past_release():
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    f.now += timedelta(hours=1)
    assert receipt(f, release) == (release, f.infra())
    before = f.infra()
    f.scenario.repository.replace(TARGET_SCOPE, "target", before.ref,
                                  changed(before, "actor:controlled", epoch=2), before.revision)
    with pytest.raises(HTTPException):
        receipt(f, release)
    assert_original_unchanged(f.scenario)


def test_changed_original_legacy_record_invalidates_a_valid_past_release():
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.scenario.binding, hold.ref)
    f.now += timedelta(hours=1)
    old = f.scenario.old_fence
    updated = changed(old, "actor:controlled")
    f.scenario.repository.replace(TARGET_SCOPE, "target", old.ref, updated, old.revision)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        receipt(f, release)
    assert f.scenario.repository.records == before
    assert updated.unresolved and updated.epoch == old.epoch


def test_past_release_does_not_extend_a_transient_preservation_read_set(monkeypatch):
    f = Fixture()
    hold = f.acquire()
    f.owner.proof_changes["read_set"] = tuple(
        subject.model_copy(update={"expires_at": f.now + timedelta(seconds=30)})
        for subject in f.review.owner_evidence.read_set
    )
    release = f.service.release(f.scenario.binding, hold.ref)
    f.now += timedelta(hours=1)

    class CurrentDatetime:
        @staticmethod
        def now(zone):
            assert zone == UTC
            return f.now

    monkeypatch.setattr(service_module, "datetime", CurrentDatetime)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        receipt(f, release)
    assert error.value.detail["code"] == "stale_read_set"
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_missing_actual_release_cannot_be_inferred_from_a_sealed_reference():
    f = Fixture()
    with pytest.raises(HTTPException) as error:
        f.service.verified_receipt(
            f.scenario.binding, "coordination-maintenance-release:missing",
            expected_inventory_digest=SOURCE, expected_source_digest=SOURCE,
            expected_configuration_digest=SOURCE, expected_invariant_digest=SOURCE,
            expected_infrastructure_binding=f.manifest.infrastructure_binding,
            expected_legacy_snapshot_digest=SOURCE)
    assert error.value.status_code == 409


class ClassificationOwner:
    """Independent local prephase proof; no native deployment or acceptance."""

    def __init__(self, fixture):
        self.fixture = fixture

    def classify(self, binding, legacy, manifest):
        f = self.fixture
        permit = f.owner.approve(binding, f.review, manifest)
        return MaintenanceClassification(
            scope_ref=binding.scope_ref, legacy_snapshot_digest=legacy.digest,
            legacy_source_digest=SOURCE, legacy_source_artifact=f.scenario.owner_artifact,
            infrastructure_binding=manifest.infrastructure_binding,
            effect_class="bounded-read-only-application-acceptance", original_outcome="unresolved",
            owner_ref=permit.owner_ref, owner_grant_ref=permit.owner_grant_ref,
            source_digest=permit.source_digest, before_configuration_digest=CONFIGURATION,
            expected_configuration_digest=manifest.expected_configuration_digest,
            expected_source_digest=manifest.expected_source_digest,
            invariant_digest=manifest.invariant_digest, manifest_digest=content_digest(manifest),
            participating_bindings=permit.participating_bindings,
            inventory_digest=permit.inventory_digest, inventory_complete=True,
            classification_verified=True, old_dispatch_excluded=True,
            participating_writers_excluded=True, legacy_records_preserved=True,
            financial_obligations_preserved=True, owner_authority_current=True,
            evidence_artifact=permit.evidence_artifact, read_set=permit.read_set,
            observed_at=f.now, expires_at=f.now + timedelta(minutes=1),
            not_before=permit.not_before, permission_expires_at=permit.expires_at,
        )


def maintenance_only_fixture():
    f = Fixture()
    f.manifest = f.manifest.model_copy(update={"expected_source_digest": "sha256:" + "b" * 64})
    service = MaintenanceReviewService(
        f.scenario.coordination, owner_port=ClassificationOwner(f), clock=f.clock)
    old = f.review.legacy
    f.review = service.create(
        f.scenario.binding, f.scenario.user, "prephase-review",
        envelope(MaintenanceReviewPayload, MaintenanceReviewPayload(
            legacy_operation_ref=old.operation_ref, legacy_effect_ref=old.effect_ref,
            legacy_target_identity=old.legacy_target_identity, manifest=f.manifest,
        )),
    )
    return f


def acquire_maintenance_only(f):
    return f.service.acquire(
        f.scenario.binding, f.review.ref, f.manifest, review_kind=MAINTENANCE_REVIEW_KIND)


def test_distinct_prephase_review_acquires_hold_and_releases_against_final_source():
    f = maintenance_only_fixture()
    hold = acquire_maintenance_only(f)
    assert hold.review_kind == MAINTENANCE_REVIEW_KIND
    assert hold.model_dump(mode="json")["review_kind"] == MAINTENANCE_REVIEW_KIND
    assert hold.permit.source_digest == SOURCE
    assert hold.manifest.expected_source_digest != SOURCE
    f.owner.proof_changes["source_digest"] = f.manifest.expected_source_digest
    release = f.service.release(f.scenario.binding, hold.ref)
    assert receipt(f, release) == (release, f.infra())
    assert_original_unchanged(f.scenario)


def test_expired_prephase_classification_does_not_auto_release_or_block_new_release_permission():
    f = maintenance_only_fixture()
    hold = acquire_maintenance_only(f)
    f.now += timedelta(minutes=6)
    assert f.infra().unresolved
    f.owner.proof_changes["source_digest"] = f.manifest.expected_source_digest
    release = f.service.release(f.scenario.binding, hold.ref)
    assert receipt(f, release) == (release, f.infra())
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("kind", ["coordination-review", "unknown-review", ""])
def test_prephase_review_cannot_be_reinterpreted_in_another_namespace(kind):
    f = maintenance_only_fixture()
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.service.acquire(f.scenario.binding, f.review.ref, f.manifest, review_kind=kind)
    assert f.scenario.repository.records == before


def test_regular_hold_keeps_its_original_namespace_wire_and_default_lookup():
    f = Fixture()
    hold = f.acquire()
    assert hold.review_kind == "coordination-review"
    assert "review_kind" not in hold.model_dump(mode="json")
    assert "expected_source_digest" not in hold.manifest.model_dump(mode="json")
    release = f.service.release(f.scenario.binding, hold.ref)
    assert receipt(f, release) == (release, f.infra())


@pytest.mark.parametrize("change", [
    {"expected_configuration_digest": "sha256:" + "e" * 64},
    {"expected_source_digest": "sha256:" + "e" * 64},
    {"expected_source_digest": None},
    {"changed_field_paths": ("/different-field",)},
])
def test_prephase_manifest_cannot_be_substituted_after_independent_classification(change):
    f = maintenance_only_fixture()
    f.manifest = f.manifest.model_copy(update=change)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        acquire_maintenance_only(f)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["omit-participant", "reorder-participants", "grant", "window"])
def test_acquisition_cannot_expand_or_reduce_signed_inventory_or_permission(change):
    f = maintenance_only_fixture()
    proof = f.review.owner_evidence
    if change in {"omit-participant", "reorder-participants"}:
        values = (proof.participating_bindings[:1] if change == "omit-participant"
                  else tuple(reversed(proof.participating_bindings)))
        f.owner.permit_changes.update(
            participating_bindings=values, inventory_digest=content_digest(values))
    elif change == "grant":
        f.owner.permit_changes["owner_grant_ref"] = "owner-grant:unclassified"
    else:
        f.owner.permit_changes["expires_at"] = proof.permission_expires_at + timedelta(seconds=1)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        acquire_maintenance_only(f)
    assert f.scenario.repository.records == before


def test_completed_intervening_infrastructure_maintenance_invalidates_prephase_acquisition():
    f = maintenance_only_fixture()
    fence = TargetFence(
        **header(f.infra_ref, TARGET_SCOPE, "service:controlled"),
        target_binding_ref=f.manifest.infrastructure_binding.shared_resource_ref,
        epoch=1, unresolved=False,
    )
    f.scenario.repository.insert(TARGET_SCOPE, "target", f.infra_ref, fence)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        acquire_maintenance_only(f)
    assert f.scenario.repository.records == before


def test_expired_classification_cannot_acquire_even_when_owner_issues_a_fresh_permit():
    f = maintenance_only_fixture()
    f.now += timedelta(minutes=3)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        acquire_maintenance_only(f)
    assert f.scenario.repository.records == before


def test_wrong_final_source_release_preserves_hold_and_original_unknown_accounting():
    f = maintenance_only_fixture()
    hold = acquire_maintenance_only(f)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.service.release(f.scenario.binding, hold.ref)
    assert f.scenario.repository.records == before
    assert f.infra().unresolved
    assert_original_unchanged(f.scenario)


def test_fresh_permit_cannot_replace_changed_independent_classification_read_authority():
    f = maintenance_only_fixture()
    f.scenario.source_digest = "sha256:" + "c" * 64
    f.owner.permit_changes["read_set"] = tuple(
        subject.model_copy(update={"digest": f.scenario.source_digest})
        for subject in f.review.owner_evidence.read_set
    )
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        acquire_maintenance_only(f)
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)
