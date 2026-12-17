"""Controlled maintenance bootstrap; no native mutation or application approval."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_onboarding_coordination import (
    AUTHORIZE_ACTION,
    CONFIGURATION,
    OLD_IDENTITY,
    SCOPE,
    SOURCE,
    Scenario,
    assert_original_unchanged,
    envelope,
    principal,
    second_application,
)
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationAuthorizePayload,
    CoordinationBinding,
    CoordinationMaintenanceManifest,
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
    OnboardingPlan,
    ReadSetSubject,
    TargetFence,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Write

AFTER_SOURCE = content_digest({"after": "explicitly-approved-source"})
AFTER_CONFIGURATION = content_digest({"after": "explicitly-approved-configuration"})


class Owner:
    def __init__(self, fixture):
        self.fixture = fixture
        self.changes = {}
        self.calls = []
        self.during_read = None

    def classify(self, binding, legacy, manifest):
        f, now = self.fixture, self.fixture.now
        self.calls.append((binding, legacy, manifest))
        other = f.scenario.acceptance.model_copy(update={
            "application_ref": "application:other-participant",
            "scope_ref": "application-environment:other-production",
            "workload_client_ref": "workload-client:other",
        })
        participants = (f.scenario.acceptance, other)
        values = dict(
            scope_ref=binding.scope_ref, legacy_snapshot_digest=legacy.digest,
            legacy_source_digest=content_digest({
                "source_revision": f.scenario.old_snapshot.source_revision,
                "sdk_release_ref": f.scenario.old_snapshot.sdk_release_ref}),
            legacy_source_artifact=f.scenario.old_snapshot.canonical_artifact,
            infrastructure_binding=manifest.infrastructure_binding,
            effect_class="bounded-read-only-application-acceptance",
            original_outcome="unresolved", owner_ref="owner:controlled-platform",
            owner_grant_ref="owner-grant:maintenance-classification",
            source_digest=SOURCE, before_configuration_digest=manifest.before_configuration_digest,
            expected_configuration_digest=manifest.expected_configuration_digest,
            expected_source_digest=manifest.expected_source_digest,
            invariant_digest=manifest.invariant_digest, manifest_digest=content_digest(manifest),
            participating_bindings=participants, inventory_digest=content_digest(participants),
            inventory_complete=True, classification_verified=True, old_dispatch_excluded=True,
            participating_writers_excluded=True, legacy_records_preserved=True,
            financial_obligations_preserved=True, owner_authority_current=True,
            evidence_artifact=f.scenario.owner_artifact,
            read_set=(ReadSetSubject(
                subject_ref="owner-policy:controlled", subject_kind="owner-policy",
                logical_revision=1, digest=SOURCE, observed_at=now,
                invalidation_rule_ref="rule:exact-owner-source"),),
            observed_at=now, expires_at=now + timedelta(minutes=2),
            not_before=now, permission_expires_at=now + timedelta(minutes=3),
        )
        values.update(self.changes)
        proof = MaintenanceClassification(**values)
        if self.during_read:
            self.during_read()
        return proof


class Fixture:
    def __init__(self, scenario=None):
        self.scenario = scenario or Scenario()
        s = self.scenario
        self.now = datetime.now(UTC)
        self.legacy = s.coordination._legacy(
            s.binding, s.old_operation.ref, s.old_effect.ref, OLD_IDENTITY,
            legacy_scope_ref=getattr(s, "legacy_scope_ref", None))
        self.manifest = CoordinationMaintenanceManifest(
            infrastructure_binding=CoordinationBinding(
                domain="shared-infrastructure", security_domain_ref=s.binding.security_domain_ref,
                shared_resource_ref=OLD_IDENTITY),
            legacy_snapshot_digest=self.legacy.digest,
            manifest_artifact=s.artifact("maintenance-manifest", {"operation": "bounded-cutover"}),
            resource_refs=(OLD_IDENTITY,), permitted_operation_codes=("update-receiver",),
            changed_field_paths=("/interceptorConfigurations",),
            before_configuration_digest=CONFIGURATION,
            expected_configuration_digest=AFTER_CONFIGURATION,
            expected_source_digest=AFTER_SOURCE,
            invariant_digest=content_digest({"original_outcome": "UNKNOWN", "ceiling": "0.160005"}),
        )
        self.owner = Owner(self)
        self.service = MaintenanceReviewService(
            s.coordination, owner_port=self.owner, clock=lambda: self.now)
        self.command = envelope(MaintenanceReviewPayload, dict(
            legacy_operation_ref=s.old_operation.ref, legacy_effect_ref=s.old_effect.ref,
            legacy_target_identity=OLD_IDENTITY,
            legacy_scope_ref=getattr(s, "legacy_scope_ref", None), manifest=self.manifest))

    def create(self, user=None, key="maintenance-review", command=None):
        s = self.scenario
        return self.service.create(s.binding, user or s.user, key, command or self.command)


def test_independent_maintenance_classification_is_immutable_and_never_renews_old_dispatch():
    f = Fixture()
    s = f.scenario
    # No acceptance owner and no newly imported application source are needed.
    s.coordination.owner_port = None
    result = f.create()
    assert result.phase == "shared-maintenance-only"
    assert result.review_digest == content_digest(result.content())
    assert result.owner_evidence.source_digest == SOURCE
    assert result.manifest.expected_source_digest == AFTER_SOURCE
    assert result.owner_evidence.source_digest != result.manifest.expected_source_digest
    assert len(result.owner_evidence.participating_bindings) == 2
    assert not hasattr(result.owner_evidence, "acceptance_binding")
    assert f.create() == result and len(f.owner.calls) == 1
    assert f.service.get(s.binding, s.user, result.ref) == result
    assert not s.port.calls
    assert_original_unchanged(s)


def test_absent_expected_source_is_omitted_for_existing_manifest_canonical_compatibility():
    f = Fixture()
    value = f.manifest.model_dump(mode="json")
    value.pop("expected_source_digest")
    old = CoordinationMaintenanceManifest.model_validate(value)
    explicit_absent = CoordinationMaintenanceManifest.model_validate({
        **value, "expected_source_digest": None})
    assert canonical_bytes(old) == canonical_bytes(value) == canonical_bytes(explicit_absent)
    assert "expected_source_digest" not in old.model_dump(mode="json")
    command = f.command.model_copy(update={
        "payload": f.command.payload.model_copy(update={"manifest": old})})
    with pytest.raises(HTTPException) as error:
        f.create(command=command)
    assert error.value.status_code == 409 and not f.owner.calls


def test_missing_independent_classification_port_fails_closed_without_writes():
    f = Fixture()
    f.service.owner_port = None
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.create()
    assert error.value.status_code == 503
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("actions", [
    ("onboarding:read", "onboarding:plan", "onboarding:apply"),
    ("onboarding:read",), ("*",),
])
def test_builder_or_wildcard_authority_cannot_create_maintenance_permission(actions):
    f = Fixture()
    with pytest.raises(HTTPException) as error:
        f.create(user=principal(actions))
    assert error.value.status_code == 403
    assert not f.owner.calls
    assert f.scenario.repository.records == f.scenario.original_records
    assert AUTHORIZE_ACTION not in actions


@pytest.mark.parametrize("field", [
    "inventory_complete", "classification_verified", "old_dispatch_excluded",
    "participating_writers_excluded", "legacy_records_preserved",
    "financial_obligations_preserved", "owner_authority_current",
])
def test_unresolved_classification_prerequisite_cannot_create_review(field):
    f = Fixture()
    f.owner.changes[field] = False
    with pytest.raises(HTTPException) as error:
        f.create()
    assert error.value.status_code == 409
    assert f.scenario.repository.records == f.scenario.original_records


@pytest.mark.parametrize("field,value", [
    ("scope_ref", "application-environment:foreign"),
    ("legacy_snapshot_digest", SOURCE),
    ("manifest_digest", SOURCE),
    ("before_configuration_digest", SOURCE),
    ("expected_configuration_digest", SOURCE),
    ("expected_source_digest", SOURCE),
    ("invariant_digest", SOURCE),
])
def test_trusted_owner_classification_cannot_rebind_manifest_source_or_scope(field, value):
    f = Fixture()
    f.owner.changes[field] = value
    with pytest.raises(HTTPException):
        f.create()
    assert f.scenario.repository.records == f.scenario.original_records


@pytest.mark.parametrize("change", ["expired-proof", "future-proof", "expired-permission",
                                    "permission-expires-during-read"])
def test_finite_permission_is_rechecked_after_slow_owner_and_preservation_work(change):
    f = Fixture()
    if change == "expired-proof":
        f.owner.changes.update(observed_at=f.now - timedelta(minutes=3),
                               expires_at=f.now - timedelta(minutes=1))
    elif change == "future-proof":
        f.owner.changes.update(observed_at=f.now + timedelta(seconds=1),
                               expires_at=f.now + timedelta(minutes=1))
    elif change == "expired-permission":
        f.owner.changes.update(not_before=f.now - timedelta(minutes=2),
                               permission_expires_at=f.now - timedelta(minutes=1))
    else:
        f.owner.during_read = lambda: setattr(f, "now", f.now + timedelta(minutes=4))
    with pytest.raises(HTTPException) as error:
        f.create()
    assert error.value.status_code == 409
    assert f.scenario.repository.records == f.scenario.original_records


@pytest.mark.parametrize("change", ["duplicate", "foreign-domain", "foreign-resource", "infrastructure",
                                    "incorrect-digest"])
def test_complete_participant_inventory_is_closed_to_one_shared_owner(change):
    f = Fixture()
    proof = f.owner.classify(f.scenario.binding, f.legacy, f.manifest)
    participants = list(proof.participating_bindings)
    if change == "duplicate":
        participants.append(participants[0])
    elif change in {"foreign-domain", "foreign-resource"}:
        field = "security_domain_ref" if change == "foreign-domain" else "shared_resource_ref"
        participants[1] = participants[1].model_copy(update={field: "resource:foreign"})
    elif change == "infrastructure":
        participants[1] = f.manifest.infrastructure_binding
    values = proof.model_dump(mode="json")
    values.update(participating_bindings=participants, inventory_digest=(
        SOURCE if change == "incorrect-digest" else content_digest(participants)))
    with pytest.raises(ValidationError):
        MaintenanceClassification.model_validate(values)


def test_old_source_archive_must_exist_in_the_exact_legacy_scope():
    first = Scenario()
    second = second_application(first)
    f = Fixture(second)
    artifact = first.old_snapshot.canonical_artifact
    data = first.repository.artifacts.pop((SCOPE, artifact.artifact_ref))
    first.repository.artifacts[(second.binding.scope_ref, artifact.artifact_ref)] = data
    with pytest.raises(HTTPException):
        f.create()
    assert not f.owner.calls  # Core verifies old canonical subject bytes before classification.


def test_cross_scope_create_and_get_require_both_exact_read_grants():
    first = Scenario()
    second = second_application(first)
    f = Fixture(second)
    new_only = principal(("onboarding:read", AUTHORIZE_ACTION), scope=second.binding.scope_ref)
    with pytest.raises(HTTPException) as error:
        f.create(user=new_only)
    assert error.value.status_code == 403 and not f.owner.calls
    review = f.create()
    with pytest.raises(HTTPException) as error:
        f.service.get(second.binding, new_only, review.ref)
    assert error.value.status_code == 403
    assert f.service.get(second.binding, second.user, review.ref) == review
    assert_original_unchanged(second)


def test_cross_scope_denied_get_does_not_read_legacy_records_or_artifact_bytes():
    first = Scenario()
    second = second_application(first)
    f = Fixture(second)
    review = f.create()
    record_reads, artifact_reads = [], []
    original_get, original_artifact = second.repository.get, second.repository.get_artifact

    def record(scope, kind, ref, model):
        record_reads.append((scope, kind, ref))
        return original_get(scope, kind, ref, model)

    def artifact(scope, descriptor):
        artifact_reads.append((scope, descriptor.artifact_ref))
        return original_artifact(scope, descriptor)

    second.repository.get, second.repository.get_artifact = record, artifact
    denied = principal(("onboarding:read",), scope=second.binding.scope_ref)
    with pytest.raises(HTTPException) as error:
        f.service.get(second.binding, denied, review.ref)
    assert error.value.status_code == 403
    assert record_reads and all(scope == second.binding.scope_ref for scope, _, _ in record_reads)
    assert not artifact_reads


def test_source_snapshot_cas_race_rolls_back_entire_maintenance_review():
    f = Fixture()
    s, original, fired = f.scenario, f.scenario.repository.transaction, False

    def transaction(actions):
        nonlocal fired
        if not fired and any(value.kind == MAINTENANCE_REVIEW_KIND for value in actions):
            fired = True
            original((Write(SCOPE, "snapshot", s.old_snapshot.ref,
                changed(s.old_snapshot, "actor:controlled", source_revision="b" * 40), 1),))
        return original(actions)

    s.repository.transaction = transaction
    with pytest.raises(HTTPException) as error:
        f.create()
    assert error.value.status_code == 409 and fired
    assert not any(key[1] == MAINTENANCE_REVIEW_KIND for key in s.repository.records)
    assert s.repository.get(TARGET_SCOPE, "target", s.old_fence.ref, TargetFence) == s.old_fence


def test_concurrent_infrastructure_hold_prevents_maintenance_review_publication():
    f = Fixture()
    s, original, fired = f.scenario, f.scenario.repository.transaction, False
    ref = target_fence_ref(f.manifest.infrastructure_binding.identity)

    def transaction(actions):
        nonlocal fired
        if not fired and any(value.kind == MAINTENANCE_REVIEW_KIND for value in actions):
            fired = True
            fence = TargetFence(
                **header(ref, TARGET_SCOPE, "actor:controlled"), target_binding_ref=OLD_IDENTITY,
                epoch=1, operation_ref="hold:concurrent", effect_ref="maintenance-effect:concurrent",
                unresolved=True)
            original((Write(TARGET_SCOPE, "target", ref, fence),))
        return original(actions)

    s.repository.transaction = transaction
    with pytest.raises(HTTPException):
        f.create()
    assert fired
    assert not any(key[1] == MAINTENANCE_REVIEW_KIND for key in s.repository.records)
    assert_original_unchanged(s)


@pytest.mark.parametrize("kind", [MAINTENANCE_REVIEW_KIND, "coordination-review"])
def test_maintenance_only_review_cannot_be_consumed_as_acceptance_plan_subject_or_permission(kind):
    f = Fixture()
    s, review = f.scenario, f.create()
    subject = ReadSetSubject(
        subject_ref=review.ref, subject_kind=kind, logical_revision=review.revision,
        digest=review.review_digest, observed_at=review.owner_evidence.observed_at,
        invalidation_rule_ref="rule:maintenance-only")
    provisional = s.plan("plan:forbidden-acceptance", s.planned(s.new_payload))
    values = provisional.model_dump(exclude={"plan_digest"})
    values["read_set"] = (subject,)
    plan = OnboardingPlan(**values, plan_digest="sha256:" + "0" * 64)
    plan = OnboardingPlan(**values, plan_digest=content_digest(plan.content()))
    s.repository.insert(SCOPE, "plan", plan.ref, plan)
    with pytest.raises(HTTPException):
        s.coordination.read_subject(s.binding, review.ref)
    with pytest.raises(HTTPException):
        s.coordination.check_plan(s.binding, plan, plan.effects[0], require_authorization=False)
    with pytest.raises(HTTPException):
        s.coordination.authorize_acceptance(s.binding, s.user, "forbidden",
            envelope(CoordinationAuthorizePayload, {
                "plan_ref": plan.ref, "plan_digest": plan.plan_digest, "effect_id": "accept"},
                subject=review.ref, revision=review.revision))
    assert not s.port.calls
    assert_original_unchanged(s)


def test_same_revision_phase_or_content_tamper_is_rejected_and_expiry_never_renews_classification():
    f = Fixture()
    review = f.create()
    f.now += timedelta(minutes=6)
    # Preservation loading is allowed for a later independently authorized
    # release; the expired classification does not become new permission.
    assert f.service._review(f.scenario.binding, review.ref) == review
    key = (SCOPE, MAINTENANCE_REVIEW_KIND, review.ref)
    values = review.model_dump(mode="json")
    values["phase"] = "application-acceptance"
    f.scenario.repository.records[key] = canonical_bytes(values)
    with pytest.raises((HTTPException, ValidationError)):
        f.service._review(f.scenario.binding, review.ref)


def test_browser_payload_cannot_supply_an_owner_assertion_or_rewrite_accounting():
    f = Fixture()
    payload = f.command.payload.model_dump(mode="json")
    with pytest.raises(ValidationError):
        MaintenanceReviewPayload.model_validate({
            **payload, "financial_obligations_preserved": True, "amount": "0"})
    proof = f.owner.classify(f.scenario.binding, f.legacy, f.manifest).model_dump(mode="json")
    with pytest.raises(ValidationError):
        MaintenanceClassification.model_validate({**proof, "acceptance_binding": f.scenario.acceptance})
    assert f.scenario.repository.records == f.scenario.original_records
