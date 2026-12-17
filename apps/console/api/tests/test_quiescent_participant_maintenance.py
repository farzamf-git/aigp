"""Exact unresolved participant preservation; controlled local state only."""

from copy import deepcopy
from datetime import timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_coordination_maintenance import Fixture as RegularFixture
from apps.console.api.tests.test_coordination_maintenance import Owner as ReleaseOwner
from apps.console.api.tests.test_maintenance_review import Fixture as ReviewFixture
from apps.console.api.tests.test_onboarding_coordination import (
    AUTHORIZE_ACTION,
    SCOPE,
    Scenario,
    assert_original_unchanged,
    principal,
    second_application,
)
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_maintenance import (
    HOLD_KIND,
    RELEASE_KIND,
    STATUS_KIND,
    CoordinationMaintenanceService,
    MaintenancePermit,
)
from aigp_console_api.onboarding.maintenance_review import (
    MAINTENANCE_REVIEW_KIND,
    exact_atomic_actions,
)
from aigp_console_api.onboarding.maintenance_review_contracts import (
    MaintenanceClassification,
    ProtectedMaintenanceParticipant,
)
from aigp_console_api.onboarding_contracts import (
    EffectiveBindingSnapshot,
    EffectRecord,
    EnvironmentBinding,
    ExecutionGrantRef,
    OnboardingJob,
    OnboardingOperation,
    OnboardingPlan,
    PlanStatus,
    TargetFence,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write


def install_protected(scenario):
    """Create a second actual dispatched intent, with its own unchanged fence."""
    s = scenario
    snapshot = s.old_snapshot.model_copy(update={
        "ref": "snapshot:protected", "source_revision": "b" * 40,
        "sdk_release_ref": "sdk-release:protected",
        "canonical_artifact": s.artifact("protected-build", {"source_revision": "b" * 40}),
    })
    s.repository.insert(s.binding.scope_ref, "snapshot", snapshot.ref, snapshot)
    plan = s.plan("plan:protected", s.planned(s.new_payload), old=True)
    plan = plan.model_copy(update={
        "subject": plan.subject.model_copy(update={
            "snapshot_ref": snapshot.ref, "snapshot_digest": snapshot.snapshot_digest}),
    })
    plan = OnboardingPlan.model_validate({
        **plan.model_dump(), "plan_digest": content_digest(plan.content()),
    })
    operation = s.old_operation.model_copy(update={
        "ref": "operation:protected", "scope_ref": s.binding.scope_ref,
        "plan_ref": plan.ref, "plan_digest": plan.plan_digest,
        "command_digest": content_digest({"independent-command": 2}),
        "command_key_ref": "command:protected",
        "execution_grant_ref": "grant:protected", "job_ref": "job:protected",
        "effect_refs": ("effect:operation:protected:accept",),
    })
    effect = EffectRecord(
        **{name: getattr(s.old_effect, name) for name in (
            "schema_version", "revision", "created_by_ref", "updated_by_ref", "created_at", "updated_at",
        )},
        ref=operation.effect_refs[0], scope_ref=s.binding.scope_ref,
        operation_ref=operation.ref, **plan.effects[0].model_dump(exclude={"payload"}),
        target_epoch=1, state="uncertain", dispatch_at=s.old_effect.dispatch_at,
    )
    grant = s.old_grant.model_copy(update={
        "ref": operation.execution_grant_ref, "grant_ref": operation.execution_grant_ref,
        "scope_ref": s.binding.scope_ref, "approved_plan_ref": plan.ref,
        "approved_plan_digest": plan.plan_digest, "allowed_effect_refs": operation.effect_refs,
    })
    fence = s.old_fence.model_copy(update={
        "ref": target_fence_ref(s.acceptance.identity),
        "operation_ref": operation.ref, "effect_ref": effect.ref,
        "target_binding_ref": effect.target_binding_ref,
    })
    job = OnboardingJob.model_validate({
        **operation.model_dump(include={
            "schema_version", "revision", "created_by_ref", "updated_by_ref", "created_at", "updated_at",
            "scope_ref",
        }),
        "ref": operation.job_ref, "operation_ref": operation.ref,
        "state": "reconciliation_required",
    })
    status = PlanStatus.model_validate({
        **job.model_dump(include={
            "schema_version", "revision", "created_by_ref", "updated_by_ref", "created_at", "updated_at",
            "scope_ref",
        }),
        "ref": "plan-status:" + plan.ref, "plan_ref": plan.ref,
        "plan_digest": plan.plan_digest, "state": "applying", "operation_ref": operation.ref,
    })
    for kind, value in (
        ("plan", plan), ("operation", operation), ("effect", effect), ("grant", grant),
        ("job", job), ("plan-status", status), ("target", fence),
    ):
        s.repository.insert(value.scope_ref, kind, value.ref, value)
    legacy = s.coordination._legacy(s.binding, operation.ref, effect.ref, s.acceptance.identity)
    return ProtectedMaintenanceParticipant(
        acceptance_binding=s.acceptance, legacy=legacy,
        legacy_source_digest=content_digest({
            "source_revision": snapshot.source_revision, "sdk_release_ref": snapshot.sdk_release_ref}),
        legacy_source_artifact=snapshot.canonical_artifact,
        effect_class="bounded-read-only-application-acceptance", original_outcome="unresolved",
        classification_verified=True, dispatch_excluded=True, financial_obligations_preserved=True,
    )


class Owner(ReleaseOwner):
    def approve(self, binding, review, manifest):
        p = review.owner_evidence
        values = dict(
            scope_ref=p.scope_ref, owner_ref=p.owner_ref, owner_grant_ref=p.owner_grant_ref,
            infrastructure_binding=p.infrastructure_binding, manifest_digest=p.manifest_digest,
            legacy_snapshot_digest=p.legacy_snapshot_digest,
            participating_bindings=p.participating_bindings, inventory_digest=p.inventory_digest,
            protected_participants=p.protected_participants, inventory_complete=True,
            owner_authority_current=True, participating_writers_excluded=True,
            source_digest=p.source_digest, current_configuration_digest=p.before_configuration_digest,
            evidence_artifact=p.evidence_artifact, read_set=p.read_set,
            not_before=p.not_before, expires_at=p.permission_expires_at,
        )
        values.update(self.permit_changes)
        result = MaintenancePermit(**values)
        if self.during_approve:
            self.during_approve()
        return result

    def verify(self, binding, review, hold, status, fence):
        self.proof_changes.setdefault("source_digest", hold.manifest.expected_source_digest)
        self.proof_changes.setdefault(
            "protected_inventory_digest", content_digest(hold.permit.protected_participants))
        self.proof_changes.setdefault("protected_records_preserved", True)
        return super().verify(binding, review, hold, status, fence)


class Fixture:
    def __init__(self, scenario=None):
        self.s = scenario or Scenario()
        self.protected = install_protected(self.s)
        self.before_records = deepcopy(self.s.repository.records)
        self.review_fixture = ReviewFixture(self.s)
        self.before_artifacts = deepcopy(self.s.repository.artifacts)
        self.review_fixture.owner.changes["protected_participants"] = (self.protected,)
        self.owner = Owner(self.s, lambda: self.review_fixture.now)
        self.service = CoordinationMaintenanceService(
            self.s.coordination, owner_port=self.owner, clock=lambda: self.review_fixture.now)
        self.review = None

    def acquire(self):
        self.review = self.review_fixture.create()
        return self.service.acquire(
            self.s.binding, self.review.ref, self.review.manifest,
            review_kind=MAINTENANCE_REVIEW_KIND)

    def preserved(self):
        for key, value in self.before_records.items():
            assert self.s.repository.records[key] == value
        assert self.s.repository.artifacts == self.before_artifacts
        assert_original_unchanged(self.s)

    def receipt(self, release):
        return self.service.verified_receipt(
            self.s.binding, release.ref,
            expected_inventory_digest=self.review.owner_evidence.inventory_digest,
            expected_source_digest=self.review.manifest.expected_source_digest,
            expected_configuration_digest=self.review.manifest.expected_configuration_digest,
            expected_invariant_digest=self.review.manifest.invariant_digest,
            expected_infrastructure_binding=self.review.manifest.infrastructure_binding,
            expected_legacy_snapshot_digest=self.review.legacy.digest)


def test_quiescent_unresolved_participant_acquire_release_preserves_both_intents_and_money():
    f = Fixture()
    hold = f.acquire()
    assert hold.permit.protected_participants == (f.protected,)
    held_fence = f.s.repository.get(
        TARGET_SCOPE, "target", f.protected.legacy.legacy_fence_ref, TargetFence)
    assert held_fence.unresolved and held_fence.epoch == 1
    release = f.service.release(f.s.binding, hold.ref)
    assert f.receipt(release)[0] == release
    f.preserved()
    assert not f.s.port.calls  # No acceptance authorization or provider call.
    assert {kind for _, kind, _ in set(f.s.repository.records) - set(f.before_records)} == {
        MAINTENANCE_REVIEW_KIND, "command", "target", HOLD_KIND, STATUS_KIND, RELEASE_KIND,
    }


@pytest.mark.parametrize("model,field", [
    (MaintenanceClassification, "protected_participants"),
    (MaintenancePermit, "protected_participants"),
])
def test_optional_protected_inventory_preserves_historical_canonical_bytes(model, field):
    f = Fixture()
    proof = f.review_fixture.owner.classify(
        f.s.binding, f.review_fixture.legacy, f.review_fixture.manifest)
    if model is MaintenancePermit:
        review = f.review_fixture.create()
        proof = f.owner.approve(f.s.binding, review, review.manifest)
    values = proof.model_dump(mode="json")
    values.pop(field)
    assert canonical_bytes(model.model_validate(values)) == canonical_bytes(values)
    assert canonical_bytes(model.model_validate({**values, field: []})) == canonical_bytes(values)


@pytest.mark.parametrize("flag", [
    "classification_verified", "dispatch_excluded", "financial_obligations_preserved",
])
def test_independent_owner_must_classify_and_exclude_every_protected_intent(flag):
    f = Fixture()
    f.review_fixture.owner.changes["protected_participants"] = (
        f.protected.model_copy(update={flag: False}),)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.s.repository.records == f.before_records


@pytest.mark.parametrize("field,value", [
    ("legacy_source_digest", "sha256:" + "f" * 64),
    ("acceptance_binding", None),
])
def test_source_and_allocation_are_independent_exact_preservation_subjects(field, value):
    f = Fixture()
    if field == "acceptance_binding":
        value = f.protected.acceptance_binding.model_copy(update={
            "application_ref": "application:foreign"})
    bad = f.protected.model_copy(update={field: value})
    f.review_fixture.owner.changes["protected_participants"] = (bad,)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.s.repository.records == f.before_records


def test_active_original_grant_cannot_be_overridden_by_pausing_or_owner_classification():
    f = Fixture()
    ref = f.protected.legacy.operation_ref
    op = f.s.repository.get(SCOPE, "operation", ref, OnboardingOperation)
    grant = f.s.repository.get(SCOPE, "grant", op.execution_grant_ref, ExecutionGrantRef)
    f.s.repository.replace(
        SCOPE, "grant", grant.ref,
        changed(grant, "owner:renewed", expires_at=f.review_fixture.now + timedelta(minutes=2)),
        grant.revision)
    before = dict(f.s.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.s.repository.records == before


def test_unclassified_unresolved_participant_still_blocks_maintenance():
    f = Fixture()
    f.review_fixture.owner.changes["protected_participants"] = ()
    with pytest.raises(HTTPException) as error:
        f.acquire()
    assert error.value.status_code == 409
    assert not any(kind == HOLD_KIND for _, kind, _ in f.s.repository.records)


def test_ordinary_acceptance_review_cannot_request_protected_maintenance_exception():
    f = RegularFixture()
    protected = install_protected(f.scenario)
    f.owner.permit_changes["protected_participants"] = (protected,)
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        f.service.acquire(f.scenario.binding, f.review.ref, f.manifest)
    assert error.value.status_code == 409
    assert f.scenario.repository.records == before


def test_exported_preservation_checks_bind_every_old_and_protected_core_revision():
    f = Fixture()
    f.review = f.review_fixture.create()
    checks = f.service.preservation_checks(f.s.binding, f.review)
    expected = {
        (record.scope_ref, record.kind, record.ref, record.revision)
        for record in (*f.review.legacy.records, *f.protected.legacy.records)
    }
    assert {(item.scope_ref, item.kind, item.ref, item.expected_revision) for item in checks} == expected
    assert len(checks) == len(expected)


@pytest.mark.parametrize("field,value", [
    ("protected_inventory_digest", None),
    ("protected_inventory_digest", "sha256:" + "f" * 64),
    ("protected_records_preserved", None),
    ("protected_records_preserved", False),
    ("owner_authority_current", False),
    ("participating_writers_excluded", False),
    ("financial_obligations_preserved", False),
])
def test_fresh_release_requires_independent_exact_protected_inventory(field, value):
    f = Fixture()
    hold = f.acquire()
    before = dict(f.s.repository.records)
    f.owner.proof_changes[field] = value
    with pytest.raises(HTTPException):
        f.service.release(f.s.binding, hold.ref)
    assert f.s.repository.records == before


@pytest.mark.parametrize("phase", ["acquire", "release"])
@pytest.mark.parametrize("kind,model", [
    ("operation", OnboardingOperation), ("effect", EffectRecord),
    ("plan", OnboardingPlan), ("target", TargetFence),
    ("grant", ExecutionGrantRef), ("binding", EnvironmentBinding),
    ("job", OnboardingJob), ("plan-status", PlanStatus),
    ("snapshot", EffectiveBindingSnapshot),
])
def test_each_protected_revision_race_rolls_back_the_entire_hold_transaction(phase, kind, model):
    f = Fixture()
    f.review = f.review_fixture.create()
    hold = None
    if phase == "release":
        hold = f.service.acquire(
            f.s.binding, f.review.ref, f.review.manifest, review_kind=MAINTENANCE_REVIEW_KIND)
    subject = next(value for value in f.protected.legacy.records if value.kind == kind)
    actual_transaction = f.s.repository.transaction
    before = dict(f.s.repository.records)
    changed_value = None

    def racing_transaction(actions):
        nonlocal changed_value
        current = f.s.repository.get(subject.scope_ref, kind, subject.ref, model)
        changed_value = changed(current, "owner:concurrent-preservation-change")
        actual_transaction((Write(subject.scope_ref, kind, subject.ref, changed_value,
                                  current.revision),))
        actual_transaction(actions)

    f.s.repository.transaction = racing_transaction
    with pytest.raises(HTTPException):
        if phase == "acquire":
            f.service.acquire(
                f.s.binding, f.review.ref, f.review.manifest,
                review_kind=MAINTENANCE_REVIEW_KIND)
        else:
            f.service.release(f.s.binding, hold.ref)
    expected = {**before, (subject.scope_ref, kind, subject.ref): canonical_bytes(changed_value)}
    assert f.s.repository.records == expected


def test_protected_record_change_after_release_invalidates_receipt_without_resolving_intent():
    f = Fixture()
    hold = f.acquire()
    release = f.service.release(f.s.binding, hold.ref)
    op = f.s.repository.get(SCOPE, "operation", f.protected.legacy.operation_ref, OnboardingOperation)
    f.s.repository.replace(SCOPE, "operation", op.ref, changed(op, "owner:changed"), op.revision)
    with pytest.raises(HTTPException):
        f.receipt(release)
    fence = f.s.repository.get(TARGET_SCOPE, "target", f.protected.legacy.legacy_fence_ref, TargetFence)
    assert fence.unresolved and fence.epoch == 1


def test_same_exact_check_is_deduplicated_but_conflicts_and_overflow_fail_closed():
    check = Check(SCOPE, "operation", "operation:protected", 1)
    assert exact_atomic_actions((check, check)) == (check,)
    with pytest.raises(HTTPException):
        exact_atomic_actions((check, Check(SCOPE, "operation", check.ref, 2)))
    with pytest.raises(HTTPException):
        exact_atomic_actions(tuple(Check(SCOPE, "operation", f"operation:{i}", 1)
                                   for i in range(101)))
    with pytest.raises(HTTPException):
        CoordinationMaintenanceService._bounded_actions(
            tuple(Check(SCOPE, "operation", f"operation:{i}", 1) for i in range(100)), reserve=1)
    with pytest.raises(HTTPException):
        exact_atomic_actions((check, Write(SCOPE, "operation", check.ref, object(), 1)))


def test_protected_inventory_is_closed_and_cannot_foreign_rebind_or_duplicate():
    f = Fixture()
    proof = f.review_fixture.owner.classify(
        f.s.binding, f.review_fixture.legacy, f.review_fixture.manifest)
    for protected in ((f.protected, f.protected), (f.protected.model_copy(update={
        "acceptance_binding": f.protected.acceptance_binding.model_copy(update={
            "security_domain_ref": "security-domain:foreign"}),
    }),)):
        with pytest.raises(ValidationError):
            MaintenanceClassification.model_validate({
                **proof.model_dump(), "protected_participants": protected,
            })


def test_builder_cannot_create_protected_maintenance_review():
    f = Fixture()
    with pytest.raises(HTTPException) as error:
        f.review_fixture.create(user=principal(("onboarding:read", "onboarding:plan")))
    assert error.value.status_code == 403
    assert f.s.repository.records == f.before_records


def test_cross_scope_protected_read_denied_before_any_protected_record_or_artifact_io():
    original = Scenario()
    protected = install_protected(original)
    selected = second_application(original)
    f = ReviewFixture(selected)
    proof = f.owner.classify(selected.binding, f.legacy, f.manifest)
    participants = (*proof.participating_bindings, original.acceptance)
    f.owner.changes.update(
        protected_participants=(protected,), participating_bindings=participants,
        inventory_digest=content_digest(participants))
    # The primary legacy is readable. The protected snapshot uses a different
    # scope here so this probe specifically exercises its additional ACL.
    foreign_scope = "application-environment:protected-unassigned"
    foreign_binding = protected.acceptance_binding.model_copy(update={"scope_ref": foreign_scope})
    fake = protected.model_copy(update={
        "acceptance_binding": foreign_binding,
        "legacy": protected.legacy.model_copy(update={
            "legacy_scope_ref": foreign_scope, "legacy_target_identity": foreign_binding.identity}),
    })
    participants = (*proof.participating_bindings, fake.acceptance_binding)
    f.owner.changes.update(
        protected_participants=(fake,), participating_bindings=participants,
        inventory_digest=content_digest(participants))
    calls = []
    get = original.repository.get

    def capture(scope, kind, ref, model):
        calls.append((scope, kind, ref))
        return get(scope, kind, ref, model)

    original.repository.get = capture
    user = principal(("onboarding:read", AUTHORIZE_ACTION),
                     scope=",".join((selected.binding.scope_ref, SCOPE)))
    with pytest.raises(HTTPException) as error:
        f.create(user=user)
    assert error.value.status_code == 403
    assert not any(scope == foreign_scope for scope, _, _ in calls)


def test_released_hold_preserves_expired_prephase_and_requires_new_release_window():
    f = Fixture()
    hold = f.acquire()
    f.review_fixture.now += timedelta(hours=1)
    release = f.service.release(f.s.binding, hold.ref)
    assert f.receipt(release)[0] == release
    assert release.verification.not_before > hold.permit.expires_at
    f.preserved()


@pytest.mark.parametrize("phase", ["review", "acquire", "release"])
@pytest.mark.parametrize("subject", ["archive", "payload"])
def test_missing_original_archive_or_payload_fails_closed_at_every_phase(phase, subject):
    f = Fixture()
    hold = None
    if phase != "review":
        f.review = f.review_fixture.create()
    if phase == "release":
        hold = f.service.acquire(
            f.s.binding, f.review.ref, f.review.manifest, review_kind=MAINTENANCE_REVIEW_KIND)
    artifact = (
        f.protected.legacy_source_artifact if subject == "archive"
        else f.protected.legacy.payload_artifact)
    del f.s.repository.artifacts[(f.protected.legacy.legacy_scope_ref, artifact.artifact_ref)]
    before = dict(f.s.repository.records)
    with pytest.raises(HTTPException):
        if phase == "review":
            f.review_fixture.create()
        elif phase == "acquire":
            f.service.acquire(
                f.s.binding, f.review.ref, f.review.manifest,
                review_kind=MAINTENANCE_REVIEW_KIND)
        else:
            f.service.release(f.s.binding, hold.ref)
    assert f.s.repository.records == before


@pytest.mark.parametrize("phase", ["acquire", "release"])
def test_permission_expiry_after_native_reads_cannot_commit_hold_or_release(phase):
    f = Fixture()
    f.review = f.review_fixture.create()
    def callback():
        f.review_fixture.now += timedelta(minutes=10)
    if phase == "acquire":
        f.owner.during_approve = callback
    else:
        hold = f.service.acquire(
            f.s.binding, f.review.ref, f.review.manifest, review_kind=MAINTENANCE_REVIEW_KIND)
        f.owner.during_verify = callback
    before = dict(f.s.repository.records)
    with pytest.raises(HTTPException):
        if phase == "acquire":
            f.service.acquire(
                f.s.binding, f.review.ref, f.review.manifest,
                review_kind=MAINTENANCE_REVIEW_KIND)
        else:
            f.service.release(f.s.binding, hold.ref)
    assert f.s.repository.records == before


def test_replayed_cross_scope_review_rechecks_current_read_permission_without_legacy_io():
    first = Scenario()
    protected = install_protected(first)
    selected = second_application(first)
    f = ReviewFixture(selected)
    classified = f.owner.classify(selected.binding, f.legacy, f.manifest)
    bindings = (*classified.participating_bindings, first.acceptance)
    f.owner.changes.update(protected_participants=(protected,),
                           participating_bindings=bindings, inventory_digest=content_digest(bindings))
    allowed = principal(("onboarding:read", AUTHORIZE_ACTION),
                        scope=",".join((selected.binding.scope_ref, SCOPE)))
    created = f.create(user=allowed)
    assert created.owner_evidence.protected_participants == (protected,)
    denied = principal(("onboarding:read", AUTHORIZE_ACTION), scope=selected.binding.scope_ref)
    calls = []
    get = first.repository.get
    first.repository.get = lambda scope, kind, ref, model: (
        calls.append((scope, kind)) or get(scope, kind, ref, model))
    with pytest.raises(HTTPException) as error:
        f.create(user=denied)
    assert error.value.status_code == 403
    assert not any(scope == SCOPE for scope, _ in calls)
