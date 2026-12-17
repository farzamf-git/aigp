"""Controlled semantic tests; no provider calls or business certification."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from aigp_console_api.auth import DevelopmentPrincipalResolver
from aigp_console_api.onboarding.coordination import (
    AUTHORIZATION_KIND,
    AUTHORIZE_ACTION,
    DISPATCH_KIND,
    REVIEW_KIND,
    STATUS_KIND,
    TARGET_SCOPE,
    CoordinationService,
    authorization_status_ref,
    dispatch_receipt_ref,
    target_fence_ref,
)
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationAuthorization,
    CoordinationAuthorizePayload,
    CoordinationBinding,
    CoordinationCurrentState,
    CoordinationDispatchReceipt,
    CoordinationOwnerEvidence,
    CoordinationOwnerGrant,
    CoordinationReviewPayload,
    CoordinationRevokePayload,
)
from aigp_console_api.onboarding.executor import OnboardingExecutor
from aigp_console_api.onboarding.service import OnboardingService, actor, header
from aigp_console_api.onboarding_contracts import (
    ApplicationAdmission,
    ArtifactRef,
    EffectiveBindingSnapshot,
    EffectPayloadRef,
    EffectPrecondition,
    EffectRecord,
    EnvironmentBinding,
    ExecutionGrantRef,
    MutationEnvelope,
    OnboardingJob,
    OnboardingOperation,
    OnboardingPlan,
    PlannedEffect,
    PlanStatus,
    ReadSetSubject,
    TargetFence,
    VerificationRecord,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, MemoryOnboardingRepository, Write

SCOPE = "application-environment:controlled-production"
SOURCE = "sha256:" + "1" * 64
CONFIGURATION = "sha256:" + "2" * 64
OLD_IDENTITY = "resource:controlled-shared-entry"


def principal(actions=("onboarding:read", "onboarding:plan", AUTHORIZE_ACTION), *, scope=SCOPE):
    return asyncio.run(DevelopmentPrincipalResolver()(
        subject="controlled-platform-owner", actions=",".join(actions), scopes=scope))


def envelope(model, payload, *, subject=None, revision=0):
    return MutationEnvelope[model](
        schema_version="aigp.onboarding.v1", subject_ref=subject,
        expected_revision=revision, payload=payload,
    )


class OwnerPort:
    def __init__(self, scenario):
        self.scenario = scenario
        self.review_changes = {}
        self.grant_changes = {}
        self.current_changes = {}
        self.during_current = None
        self.calls = []

    def review(self, binding, legacy, requested):
        self.calls.append("review")
        now = datetime.now(UTC)
        value = dict(
            scope_ref=binding.scope_ref, legacy_snapshot_digest=legacy.digest,
            acceptance_binding=self.scenario.acceptance,
            infrastructure_binding=CoordinationBinding(
                domain="shared-infrastructure", security_domain_ref=binding.security_domain_ref,
                shared_resource_ref=OLD_IDENTITY,
            ),
            effect_class="application-acceptance", classification_verified=True,
            old_dispatch_excluded=True, participating_writers_excluded=True,
            legacy_records_preserved=True, financial_obligations_preserved=True,
            original_outcome="unresolved", source_authority_ref="authority:controlled-source",
            source_digest=SOURCE, current_configuration_digest=CONFIGURATION,
            obligations_inventory_digest=content_digest({"unknown": "0.160005"}),
            owner_ref="owner:controlled-platform", evidence_artifact=self.scenario.owner_artifact,
            read_set=(ReadSetSubject(
                subject_ref="owner-policy:controlled", subject_kind="owner-policy",
                logical_revision=1, digest=SOURCE, observed_at=now,
                invalidation_rule_ref="rule:exact-owner-source",
            ),),
            observed_at=now, expires_at=now + timedelta(minutes=5),
        )
        value.update(self.review_changes)
        return CoordinationOwnerEvidence(**value)

    def authorize(self, binding, review, plan, effect, requesting_principal):
        self.calls.append("authorize")
        now = datetime.now(UTC)
        value = dict(
            scope_ref=binding.scope_ref, review_digest=review.review_digest, plan_ref=plan.ref,
            plan_digest=plan.plan_digest, effect_id=effect.effect_id,
            owner_grant_ref="owner-grant:controlled", owner_ref=review.owner_evidence.owner_ref,
            source_digest=review.owner_evidence.source_digest,
            current_configuration_digest=review.owner_evidence.current_configuration_digest,
            evidence_artifact=self.scenario.owner_artifact,
            not_before=now, expires_at=min(plan.expires_at, review.owner_evidence.expires_at),
        )
        value.update(self.grant_changes)
        return CoordinationOwnerGrant(**value)

    def current(self, binding, review, authorization, plan):
        self.calls.append("current")
        if self.during_current:
            self.during_current()
        now = datetime.now(UTC)
        value = dict(
            scope_ref=binding.scope_ref, review_digest=review.review_digest, plan_digest=plan.plan_digest,
            owner_grant_ref=authorization.owner_grant.owner_grant_ref,
            source_digest=SOURCE, current_configuration_digest=CONFIGURATION,
            owner_authority_current=True, old_dispatch_excluded=True,
            participating_writers_excluded=True, financial_obligations_preserved=True,
            observed_at=now, expires_at=now + timedelta(minutes=1),
        )
        value.update(self.current_changes)
        return CoordinationCurrentState(**value)


class Scenario:
    def __init__(self):
        self.repository = MemoryOnboardingRepository()
        self.service = OnboardingService(self.repository)
        self.user = principal()
        self.now = datetime.now(UTC)
        self.binding = EnvironmentBinding(
            **header("binding:controlled", SCOPE, actor(self.user)),
            application_ref="application:controlled", environment="environment:production",
            security_domain_ref="security-domain:local", environment_policy_ref="policy:controlled",
            platform_baseline_ref="baseline:platform", platform_baseline_version=1,
            platform_baseline_digest=SOURCE, application_baseline_ref="baseline:application",
            application_baseline_version=1, application_baseline_digest=SOURCE,
            source_policy_ref="source-policy:controlled", admission_ref="admission:controlled",
        )
        self.acceptance = CoordinationBinding(
            domain="application-acceptance", security_domain_ref=self.binding.security_domain_ref,
            shared_resource_ref=OLD_IDENTITY, application_ref=self.binding.application_ref,
            environment=self.binding.environment, scope_ref=SCOPE,
            workload_client_ref="workload-client:controlled",
            tool_binding_ref="tool-binding:controlled-operation",
        )
        self.repository.insert(SCOPE, "binding", self.binding.ref, self.binding)
        self.owner_artifact = self.artifact("owner-evidence", {"old_outcome": "UNKNOWN"})
        self.old_payload = self.artifact("old-payload", {"input": "original-read"})
        self.new_payload = self.artifact("new-payload", {"input": "fresh-read"})
        self.old_snapshot = EffectiveBindingSnapshot(
            **header("snapshot:controlled", SCOPE, actor(self.user)),
            draft_ref="draft:original", draft_revision=1,
            source_revision="a" * 40, sdk_release_ref="sdk-release:original",
            compiler_version="compiler:original",
            canonical_artifact=self.artifact("original-build", {"source_revision": "a" * 40}),
            system_digest=SOURCE, effective_control_digest=SOURCE,
            configuration_digest=SOURCE, contract_manifest_digest=SOURCE,
            reference_digest=SOURCE, parent_provenance=(), resolved_bindings=(),
            secret_reference_policy_ref="policy:secret-references", read_set=(),
            snapshot_digest=SOURCE,
        )
        self.repository.insert(SCOPE, "snapshot", self.old_snapshot.ref, self.old_snapshot)
        old_effect = self.planned(self.old_payload, kind="controlled-acceptance-v1")
        self.old_plan = self.plan("plan:old", old_effect, old=True)
        self.old_operation = OnboardingOperation(
            **header("operation:old", SCOPE, actor(self.user)),
            plan_ref=self.old_plan.ref, plan_digest=self.old_plan.plan_digest,
            command_digest=content_digest({"original-command": 1}), command_key_ref="command:old",
            requested_by_ref=actor(self.user), execution_grant_ref="grant:old", job_ref="job:old",
            state="reconciliation_required", effect_refs=("effect:operation:old:accept",),
        )
        self.old_effect = EffectRecord(
            **header(self.old_operation.effect_refs[0], SCOPE, actor(self.user)),
            operation_ref=self.old_operation.ref, **old_effect.model_dump(exclude={"payload"}),
            target_epoch=1, state="uncertain", dispatch_at=self.now - timedelta(hours=1),
        )
        self.old_grant = ExecutionGrantRef(
            **header("grant:old", SCOPE, actor(self.user)), grant_ref="grant:old",
            issuer_ref="issuer:controlled", approved_plan_ref=self.old_plan.ref,
            approved_plan_digest=self.old_plan.plan_digest, actor_ref=actor(self.user),
            allowed_effect_refs=self.old_operation.effect_refs,
            not_before=self.now - timedelta(hours=2), expires_at=self.now - timedelta(hours=1),
            authorization_evidence_ref="evidence:old-authority",
        )
        self.old_fence = TargetFence(
            **header(target_fence_ref(OLD_IDENTITY), TARGET_SCOPE, actor(self.user)),
            target_binding_ref=old_effect.target_binding_ref, epoch=1,
            operation_ref=self.old_operation.ref, effect_ref=self.old_effect.ref, unresolved=True,
        )
        records = (
            ("plan", self.old_plan), ("operation", self.old_operation),
            ("effect", self.old_effect), ("grant", self.old_grant),
            ("target", self.old_fence),
            ("job", OnboardingJob(**header("job:old", SCOPE, actor(self.user)),
                                 operation_ref=self.old_operation.ref, state="reconciliation_required")),
            ("plan-status", PlanStatus(
                **header("plan-status:" + self.old_plan.ref, SCOPE, actor(self.user)),
                plan_ref=self.old_plan.ref, plan_digest=self.old_plan.plan_digest,
                state="applying", operation_ref=self.old_operation.ref,
            )),
        )
        for kind, record in records:
            self.repository.insert(record.scope_ref, kind, record.ref, record)
        self.original_records = dict(self.repository.records)
        self.source_digest = SOURCE
        self.port = OwnerPort(self)
        self.coordination = CoordinationService(self.service, owner_port=self.port)
        self.service.read_set_resolver = self.resolve
        self.service.adapters["controlled-acceptance-v2"] = SimpleNamespace(
            owner="controlled", adapter_ref="adapter:controlled-acceptance-v2", adapter_version="2",
            actions=frozenset(("controlled:accept",)), purposes=frozenset(("activation",)),
            destructive=False, replacement=False,
            target_identity=lambda effect, binding: target_fence_ref(self.acceptance.identity))

    def artifact(self, name, values):
        data = canonical_bytes(values)
        descriptor = ArtifactRef(
            artifact_ref="artifact:" + name, digest=content_digest(values),
            media_type="application/json", size_bytes=len(data),
            schema_ref="schema:controlled-coordination-evidence",
            publisher_ref="publisher:controlled-owner",
        )
        self.repository.put_artifact(self.binding.scope_ref, descriptor, data)
        return descriptor

    def planned(self, descriptor, *, kind="controlled-acceptance-v2"):
        return PlannedEffect(
            effect_id="accept", owner="controlled", adapter_ref="adapter:" + kind,
            adapter_version="1" if kind.endswith("v1") else "2", action="controlled:accept",
            target_binding_ref="target:controlled-production", dependency_ids=(),
            payload=EffectPayloadRef(kind=kind, owner_schema_ref=descriptor.schema_ref,
                                    owner_schema_version="1", input_artifact=descriptor),
            precondition=EffectPrecondition(
                ownership_receipt_ref="receipt:controlled-ownership",
                required_grant_actions=("controlled:accept",), target_epoch=0,
                conflict_policy_ref="rule:controlled-coordination",
            ),
            desired_postcondition_digest=descriptor.digest,
        )

    def plan(self, ref, effect, *, review=None, old=False):
        values = dict(
            **header(ref, self.binding.scope_ref, actor(self.user),
                     now=self.now - timedelta(hours=2) if old else None),
            purpose="activation",
            subject=dict(kind="effective-binding-snapshot", snapshot_ref="snapshot:controlled",
                         snapshot_digest=SOURCE),
            read_set=(ReadSetSubject(
                subject_ref=self.binding.ref, subject_kind="environment-binding",
                logical_revision=self.binding.revision,
                observed_at=self.now - timedelta(hours=2),
                invalidation_rule_ref="rule:exact-environment-binding",
            ),) if old else (() if review is None else (
                self.coordination.read_subject(self.binding, review.ref),)),
            effects=(effect,), compensation_policy=dict(
                mode="separately_approved", expected_postcondition_rule_ref="rule:preserve-unknown"),
            expires_at=self.now - timedelta(hours=1) if old else datetime.now(UTC) + timedelta(minutes=4),
            issuer_ref="issuer:controlled",
        )
        provisional = OnboardingPlan(**values, plan_digest="sha256:" + "0" * 64)
        return OnboardingPlan(**values, plan_digest=content_digest(provisional.content()))

    def resolve(self, binding, subject):
        if subject.subject_kind == "coordination-review":
            return self.coordination.resolve_read_subject(binding, subject)
        if subject.subject_kind == "owner-policy":
            return SimpleNamespace(revision=1, digest=self.source_digest, provider_version=None)
        return None

    def review_envelope(self, **updates):
        values = dict(legacy_operation_ref=self.old_operation.ref, legacy_effect_ref=self.old_effect.ref,
                      legacy_target_identity=OLD_IDENTITY, acceptance_binding=self.acceptance,
                      legacy_scope_ref=getattr(self, "legacy_scope_ref", None))
        values.update(updates)
        return envelope(CoordinationReviewPayload, values)

    def review(self):
        return self.coordination.create_review(self.binding, self.user, "review", self.review_envelope())

    def ready_plan(self, review):
        plan = self.plan("plan:fresh", self.planned(self.new_payload), review=review)
        self.repository.insert(self.binding.scope_ref, "plan", plan.ref, plan)
        status = PlanStatus(
            **header("plan-status:" + plan.ref, self.binding.scope_ref, actor(self.user)),
            plan_ref=plan.ref, plan_digest=plan.plan_digest,
        )
        self.repository.insert(self.binding.scope_ref, "plan-status", status.ref, status)
        return plan

    def authorize(self, plan, review):
        command = envelope(CoordinationAuthorizePayload,
            dict(plan_ref=plan.ref, plan_digest=plan.plan_digest, effect_id="accept"),
            subject=review.ref, revision=review.revision)
        return self.coordination.authorize_acceptance(self.binding, self.user, "authorize", command)

    def ready(self):
        review = self.review()
        plan = self.ready_plan(review)
        authorization = self.authorize(plan, review)
        return review, plan, authorization

    def new_execution(self, plan, *, suffix="fresh"):
        operation_ref = "operation:" + suffix
        grant_ref = "grant:" + suffix
        operation = OnboardingOperation(
            **header(operation_ref, self.binding.scope_ref, actor(self.user)), plan_ref=plan.ref,
            plan_digest=plan.plan_digest, command_digest=content_digest({"fresh-command": 1}),
            command_key_ref="command:fresh", requested_by_ref=actor(self.user),
            execution_grant_ref=grant_ref, job_ref="job:" + suffix, state="running",
            effect_refs=("effect:" + operation_ref + ":accept",),
        )
        grant = ExecutionGrantRef(
            **header(grant_ref, self.binding.scope_ref, actor(self.user)), grant_ref=grant_ref,
            issuer_ref="issuer:controlled", approved_plan_ref=plan.ref,
            approved_plan_digest=plan.plan_digest, actor_ref=actor(self.user),
            allowed_effect_refs=operation.effect_refs,
            not_before=datetime.now(UTC), expires_at=plan.expires_at,
            authorization_evidence_ref="evidence:fresh-authority",
        )
        effect = EffectRecord(
            **header(operation.effect_refs[0], self.binding.scope_ref, actor(self.user)),
            operation_ref=operation.ref, **plan.effects[0].model_dump(exclude={"payload"}),
            target_epoch=1, state="dispatching", dispatch_at=datetime.now(UTC),
        )
        self.repository.insert(self.binding.scope_ref, "operation", operation.ref, operation)
        self.repository.insert(self.binding.scope_ref, "grant", grant.ref, grant)
        return operation, effect, grant

    def revoke(self, authorization):
        if not hasattr(self, "revoke_command"):
            _, status = self.coordination.authorization_for_plan(
                self.binding, self.repository.get(SCOPE, "plan", authorization.plan_ref, OnboardingPlan))
            self.revoke_command = envelope(
                CoordinationRevokePayload, {"reason_code": "owner_revoked"},
                subject=status.ref, revision=status.revision)
        return self.coordination.revoke_authorization(
            self.binding, self.user, authorization.ref, "revoke",
            self.revoke_command)


def assert_original_unchanged(scenario):
    for key, data in scenario.original_records.items():
        assert scenario.repository.records[key] == data


def test_binding_codec_has_only_stable_owner_material():
    scenario = Scenario()
    binding = scenario.acceptance
    assert set(binding.identity_material) == {
        "domain", "security_domain_ref", "shared_resource_ref", "application_ref",
        "environment", "scope_ref", "workload_client_ref", "tool_binding_ref",
    }
    assert binding.identity == "coordination:application-acceptance:" + content_digest(
        binding.identity_material).removeprefix("sha256:")
    assert "schema_version" not in binding.identity_material
    assert binding.identity != binding.model_copy(update={"scope_ref": "application-environment:other"}).identity
    infrastructure = CoordinationBinding(domain="shared-infrastructure",
        security_domain_ref="security-domain:local", shared_resource_ref=OLD_IDENTITY)
    assert len(infrastructure.identity_material) == 3
    for field in ("release", "configuration_digest", "attempt_ref", "adapter_version"):
        with pytest.raises(ValidationError):
            CoordinationBinding.model_validate({**binding.model_dump(), field: "not-an-identity"})


class CapturingOwnerPort(OwnerPort):
    """Controlled owner for exact core capture/terminal CAS semantics."""

    def __init__(self, scenario):
        super().__init__(scenario)
        self.during_capture = None
        self.during_complete = None
        self.strict_current_available = True

    def current(self, *args):
        if not self.strict_current_available:
            raise ValueError("Controlled aggregate counter changed after dispatch")
        return super().current(*args)

    def capture_dispatch(self, *args):
        self.calls.append("capture")
        if self.during_capture:
            self.during_capture()
        return ()

    def complete(self, binding, review, authorization, plan, operation, effects, grant, receipt, records):
        self.calls.append("complete")
        if self.during_complete:
            self.during_complete()
        # Empty counter inventory models a generic nonmonetary owner. Financial
        # native-owner tests exercise the real shared-SDK transition separately.
        return super().current(binding, review, authorization, plan)


def captured_completion():
    scenario = Scenario()
    scenario.port = CapturingOwnerPort(scenario)
    scenario.coordination.owner_port = scenario.port
    review = scenario.review()
    provisional = scenario.plan("plan:fresh", scenario.planned(scenario.new_payload), review=review)
    content = provisional.model_dump(mode="json", exclude={"plan_digest"})
    content["read_set"].append(ReadSetSubject(
        subject_ref=scenario.binding.ref, subject_kind="environment-binding",
        logical_revision=scenario.binding.revision, observed_at=datetime.now(UTC),
        invalidation_rule_ref="rule:exact-environment-binding",
    ).model_dump(mode="json"))
    provisional = OnboardingPlan(**content, plan_digest="sha256:" + "0" * 64)
    plan = OnboardingPlan(**content, plan_digest=content_digest(provisional.content()))
    scenario.repository.insert(SCOPE, "plan", plan.ref, plan)
    initial_status = PlanStatus(
        **header("plan-status:" + plan.ref, SCOPE, actor(scenario.user)),
        plan_ref=plan.ref, plan_digest=plan.plan_digest,
    )
    scenario.repository.insert(SCOPE, "plan-status", initial_status.ref, initial_status)
    authorization = scenario.authorize(plan, review)
    operation, effect, grant = scenario.new_execution(plan)
    target_ref = target_fence_ref(scenario.acceptance.identity)
    claimed = TargetFence(
        **header(target_ref, TARGET_SCOPE, actor(scenario.user)),
        target_binding_ref=effect.target_binding_ref, epoch=effect.target_epoch,
        operation_ref=operation.ref, effect_ref=effect.ref, unresolved=True,
    )
    actions = scenario.coordination.dispatch_actions(
        scenario.binding, plan, operation, effect, grant, first_intent=True,
    )
    scenario.coordination.validate_dispatch_actions(
        actions, scenario.binding, plan, operation, effect, grant, first_intent=True,
    )
    scenario.repository.transaction((*actions, Write(SCOPE, "effect", effect.ref, effect),
                                     Write(TARGET_SCOPE, "target", claimed.ref, claimed)))
    now = datetime.now(UTC)
    verification = VerificationRecord(
        **header("verification:current-effect", SCOPE, actor(scenario.user)),
        subject_ref=effect.target_binding_ref, subject_digest=effect.desired_postcondition_digest,
        check_id="controlled-current-read", check_version="1", source="controlled",
        outcome="passed", observed_at=now, expires_at=now + timedelta(minutes=1),
        evidence_artifact=scenario.artifact("current-verification", {"operation_ref": operation.ref}),
        coverage="Controlled exact current effect",
    )
    verified = changed(effect, actor(scenario.user), state="verified",
                       postcondition_digest=effect.desired_postcondition_digest,
                       verification_refs=(verification.ref,))
    released = changed(claimed, actor(scenario.user), operation_ref=None, effect_ref=None, unresolved=False)
    status = scenario.repository.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus)
    applying = changed(status, actor(scenario.user), state="applying", operation_ref=operation.ref)
    scenario.repository.transaction((
        Write(SCOPE, "effect", effect.ref, verified, effect.revision),
        Write(SCOPE, "verification", verification.ref, verification),
        Write(TARGET_SCOPE, "target", released.ref, released, claimed.revision),
        Write(SCOPE, "plan-status", applying.ref, applying, status.revision),
    ))
    return scenario, plan, authorization, operation, verified, grant, verification, released


def completion_actions(values):
    scenario, plan, _, operation, effect, grant, verification, _ = values
    return scenario.coordination.completion_checks(
        scenario.binding, plan, operation, (effect,), grant, (verification,),
    )


def test_dispatch_baseline_is_atomic_create_only_and_never_recreated_on_postclaim_send():
    scenario = Scenario()
    scenario.port = CapturingOwnerPort(scenario)
    scenario.coordination.owner_port = scenario.port
    _, plan, _ = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    actions = scenario.coordination.dispatch_actions(
        scenario.binding, plan, operation, effect, grant, first_intent=True,
    )
    writes = tuple(value for value in actions if isinstance(value, Write))
    assert len(writes) == 1 and writes[0].kind == DISPATCH_KIND
    assert writes[0].value.operation_ref == operation.ref
    assert writes[0].value.receipt_digest == content_digest(writes[0].value.content())
    scenario.repository.transaction((*actions, Write(SCOPE, "effect", effect.ref, effect)))
    checks = scenario.coordination.dispatch_actions(
        scenario.binding, plan, operation, effect, grant,
    )
    assert all(isinstance(value, Check) for value in checks)
    assert sum(value.kind == DISPATCH_KIND for value in checks) == 1
    assert scenario.port.calls.count("capture") == 1
    with pytest.raises(HTTPException):
        scenario.coordination.dispatch_actions(
            scenario.binding, plan, operation, effect, grant, first_intent=True,
        )
    assert_original_unchanged(scenario)


def test_missing_capture_hook_or_postclaim_missing_receipt_cannot_dispatch():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    for first in (True, False):
        with pytest.raises(HTTPException):
            scenario.coordination.dispatch_actions(
                scenario.binding, plan, operation, effect, grant, first_intent=first,
            )
    assert scenario.repository.get(SCOPE, DISPATCH_KIND,
        dispatch_receipt_ref(operation.ref, effect.ref), CoordinationDispatchReceipt) is None
    assert_original_unchanged(scenario)


def test_revoke_during_baseline_capture_cannot_leave_an_orphan_receipt_or_intent():
    scenario = Scenario()
    scenario.port = CapturingOwnerPort(scenario)
    scenario.coordination.owner_port = scenario.port
    _, plan, authorization = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    scenario.port.during_capture = lambda: scenario.revoke(authorization)
    with pytest.raises(HTTPException):
        actions = scenario.coordination.dispatch_actions(
            scenario.binding, plan, operation, effect, grant, first_intent=True,
        )
        scenario.repository.transaction((*actions, Write(SCOPE, "effect", effect.ref, effect)))
    assert scenario.repository.get(SCOPE, "effect", effect.ref, EffectRecord) is None
    assert scenario.repository.get(SCOPE, DISPATCH_KIND,
        dispatch_receipt_ref(operation.ref, effect.ref), CoordinationDispatchReceipt) is None
    assert_original_unchanged(scenario)


def test_completion_uses_own_transition_hook_and_preserves_legacy_records():
    values = captured_completion()
    scenario = values[0]
    scenario.port.strict_current_available = False
    actions = completion_actions(values)
    assert all(isinstance(value, Check) for value in actions)
    scenario.repository.transaction(actions)
    assert "complete" in scenario.port.calls
    assert any(value.kind == DISPATCH_KIND for value in actions)
    assert any(value.ref == values[7].ref for value in actions)
    assert_original_unchanged(scenario)


@pytest.mark.parametrize("failure", [
    "missing-receipt", "foreign-op", "foreign-epoch", "revoked-grant", "expired-verification",
    "foreign-verification", "wrong-postcondition", "changed-legacy", "changed-source",
])
def test_completion_rejects_unsealed_mismatched_or_stale_own_operation(failure):
    values = list(captured_completion())
    scenario, plan, _, operation, effect, grant, verification, _ = values
    if failure == "missing-receipt":
        del scenario.repository.records[(SCOPE, DISPATCH_KIND, dispatch_receipt_ref(operation.ref, effect.ref))]
    elif failure == "foreign-op":
        values[3] = operation.model_copy(update={"ref": "operation:foreign"})
    elif failure == "foreign-epoch":
        values[4] = effect.model_copy(update={"target_epoch": 2})
    elif failure == "revoked-grant":
        values[5] = grant.model_copy(update={"revocation_status": "revoked"})
    elif failure == "expired-verification":
        values[6] = verification.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    elif failure == "foreign-verification":
        values[6] = verification.model_copy(update={"subject_digest": SOURCE})
    elif failure == "wrong-postcondition":
        values[4] = effect.model_copy(update={"postcondition_digest": SOURCE})
    elif failure == "changed-legacy":
        changed_old = changed(scenario.old_fence, actor(scenario.user))
        scenario.repository.replace(TARGET_SCOPE, "target", changed_old.ref, changed_old,
                                    scenario.old_fence.revision)
    else:
        scenario.port.current_changes["source_digest"] = CONFIGURATION
    with pytest.raises(HTTPException):
        completion_actions(values)


@pytest.mark.parametrize("failure", ["revoke", "new-epoch", "grant", "binding", "verification"])
def test_completion_checks_fence_races_in_same_final_admission_transaction(failure):
    values = captured_completion()
    scenario, _, authorization, _, effect, grant, verification, target = values
    actions = completion_actions(values)
    if failure == "revoke":
        scenario.revoke(authorization)
    else:
        kind, record, scope = {
            "new-epoch": ("target", target, TARGET_SCOPE),
            "grant": ("grant", grant, SCOPE),
            "binding": ("binding", scenario.binding, SCOPE),
            "verification": ("verification", verification, SCOPE),
        }[failure]
        updates = {"epoch": target.epoch + 1} if failure == "new-epoch" else {}
        updated = changed(record, actor(scenario.user), **updates)
        scenario.repository.replace(scope, kind, record.ref, updated, record.revision)
    new_result = changed(effect, actor(scenario.user), observed_at=datetime.now(UTC))
    before = dict(scenario.repository.records)
    with pytest.raises(HTTPException):
        scenario.repository.transaction((*actions,
            Write(SCOPE, "controlled-admission-result", new_result.ref, new_result)))
    assert scenario.repository.records == before


def test_revocation_during_completion_owner_io_denies_final_checks():
    values = captured_completion()
    scenario, _, authorization, *_ = values
    scenario.port.during_complete = lambda: scenario.revoke(authorization)
    with pytest.raises(HTTPException):
        completion_actions(values)
    assert_original_unchanged(scenario)


def test_completion_clock_cannot_extend_permission_during_owner_callback():
    values = captured_completion()
    scenario = values[0]
    clock = {"now": datetime.now(UTC)}
    scenario.coordination.clock = lambda: clock["now"]
    scenario.port.during_complete = lambda: clock.update(now=values[5].expires_at)
    with pytest.raises(HTTPException):
        completion_actions(values)
    assert_original_unchanged(scenario)


def test_real_executor_finish_activates_only_through_exact_completion_cas():
    values = captured_completion()
    scenario, plan, _, operation, effect, grant, _, _ = values
    registration = scenario.service.adapters[plan.effects[0].payload.kind]
    registration.coordination_guard = scenario.coordination
    registration.validate_effect = lambda effect, binding: None
    authorizations = []
    scenario.service.authority = SimpleNamespace(
        authorize=lambda *args, **kwargs: authorizations.append((args, kwargs)),
    )
    job = OnboardingJob(**header(operation.job_ref, SCOPE, actor(scenario.user)),
                        operation_ref=operation.ref, state="running")
    scenario.repository.insert(SCOPE, "job", job.ref, job)
    admission = ApplicationAdmission(
        **header(scenario.binding.admission_ref, SCOPE, actor(scenario.user)),
        application_ref=scenario.binding.application_ref, environment=scenario.binding.environment,
        policy_ref="policy:controlled", last_transition_reason="controlled_quarantine",
    )
    scenario.repository.insert(SCOPE, "admission", admission.ref, admission)
    scenario.port.strict_current_available = False
    result = OnboardingExecutor(scenario.service)._finish(scenario.binding, plan, operation)
    assert result.state == "succeeded"
    current_admission = scenario.repository.get(SCOPE, "admission", admission.ref, ApplicationAdmission)
    assert current_admission.state == "active"
    assert current_admission.activation_plan_digest == plan.plan_digest
    assert current_admission.verification_refs == effect.verification_refs
    assert authorizations[0][0][0] == grant and authorizations[0][1] == {"mutation": True}
    assert_original_unchanged(scenario)


def test_executor_final_cas_revocation_leaves_verified_outcome_and_admission_quarantined():
    values = captured_completion()
    scenario, plan, authorization, operation, _, _, _, _ = values
    registration = scenario.service.adapters[plan.effects[0].payload.kind]
    registration.coordination_guard = scenario.coordination
    registration.validate_effect = lambda effect, binding: None
    scenario.service.authority = SimpleNamespace(authorize=lambda *args, **kwargs: None)
    scenario.repository.insert(SCOPE, "job", operation.job_ref,
        OnboardingJob(**header(operation.job_ref, SCOPE, actor(scenario.user)),
                      operation_ref=operation.ref, state="running"))
    admission = ApplicationAdmission(
        **header(scenario.binding.admission_ref, SCOPE, actor(scenario.user)),
        application_ref=scenario.binding.application_ref, environment=scenario.binding.environment,
        policy_ref="policy:controlled", last_transition_reason="controlled_quarantine",
    )
    scenario.repository.insert(SCOPE, "admission", admission.ref, admission)
    transaction = scenario.repository.transaction

    def revoke_at_final_write(actions):
        if any(isinstance(value, Write) and value.kind == "admission" for value in actions):
            scenario.revoke(authorization)
        transaction(actions)

    scenario.repository.transaction = revoke_at_final_write
    with pytest.raises(HTTPException):
        OnboardingExecutor(scenario.service)._finish(scenario.binding, plan, operation)
    assert scenario.repository.get(SCOPE, "operation", operation.ref, OnboardingOperation) == operation
    assert scenario.repository.get(SCOPE, "admission", admission.ref, ApplicationAdmission) == admission
    assert scenario.repository.get(SCOPE, "effect", values[4].ref, EffectRecord) == values[4]
    assert_original_unchanged(scenario)


def test_executor_rejects_arbitrary_trusted_provider_writes_even_with_noop_validator():
    from aigp_console_api.onboarding.executor import ExecutionContext

    values = captured_completion()
    scenario, plan, _, operation, effect, grant, _, _ = values
    fake = SimpleNamespace(
        dispatch_actions=lambda *args, **kwargs: (
            Write(SCOPE, "financial-reset", effect.ref, effect),
        ),
        validate_dispatch_actions=lambda actions, *args, **kwargs: actions,
    )
    registration = SimpleNamespace(coordination_guard=fake)
    context = ExecutionContext(scenario.binding, plan, operation, effect, grant, None)
    with pytest.raises(HTTPException):
        OnboardingExecutor(scenario.service)._coordination_checks(context, registration, first_intent=True)


@pytest.mark.parametrize("change", [
    {"workload_client_ref": None}, {"domain": "shared-infrastructure"},
    {"environment": None}, {"tool_binding_ref": None},
])
def test_binding_rejects_missing_scope_or_app_specific_infrastructure(change):
    with pytest.raises(ValidationError):
        CoordinationBinding.model_validate({**Scenario().acceptance.model_dump(), **change})


def test_missing_owner_port_fails_without_review_or_legacy_changes():
    scenario = Scenario()
    scenario.coordination.owner_port = None
    with pytest.raises(HTTPException) as error:
        scenario.review()
    assert error.value.status_code == 503
    assert scenario.repository.records == scenario.original_records


@pytest.mark.parametrize("field", [
    "classification_verified", "old_dispatch_excluded", "participating_writers_excluded",
    "legacy_records_preserved", "financial_obligations_preserved",
])
def test_unresolved_owner_prerequisite_denies_review(field):
    scenario = Scenario()
    scenario.port.review_changes[field] = False
    with pytest.raises(HTTPException) as error:
        scenario.review()
    assert error.value.status_code == 409
    assert scenario.repository.records == scenario.original_records


@pytest.mark.parametrize("field,value", [
    ("scope_ref", "application-environment:other"),
    ("legacy_snapshot_digest", CONFIGURATION),
    ("source_digest", CONFIGURATION),
    ("original_outcome", "succeeded"),
])
def test_wrong_owner_source_scope_or_outcome_denies_review(field, value):
    scenario = Scenario()
    scenario.port.review_changes[field] = value
    if field == "source_digest":
        # Source evidence must itself name the same authoritative source.
        scenario.source_digest = CONFIGURATION
    with pytest.raises(HTTPException):
        scenario.review()
    assert scenario.repository.records == scenario.original_records


@pytest.mark.parametrize("changes", [
    {"application_ref": "application:other"}, {"scope_ref": "application-environment:other"},
    {"environment": "environment:validation"}, {"security_domain_ref": "security-domain:other"},
    {"workload_client_ref": "workload-client:unapproved"},
    {"tool_binding_ref": "tool-binding:unapproved"},
])
def test_request_cannot_select_an_unapproved_coordination_scope(changes):
    scenario = Scenario()
    requested = CoordinationBinding.model_validate({**scenario.acceptance.model_dump(), **changes})
    with pytest.raises(HTTPException):
        scenario.coordination.create_review(scenario.binding, scenario.user, "wrong-scope",
                                            scenario.review_envelope(acceptance_binding=requested))
    assert scenario.repository.records == scenario.original_records


def test_role_and_security_domain_checked_before_any_owner_or_cross_scope_read():
    scenario = Scenario()
    observer = principal(("onboarding:read",))
    with pytest.raises(HTTPException) as error:
        scenario.coordination.create_review(scenario.binding, observer, "observer", scenario.review_envelope())
    assert error.value.status_code == 403
    assert not scenario.port.calls
    foreign = principal(scope="application-environment:other")
    with pytest.raises(HTTPException) as error:
        scenario.coordination.get_review(scenario.binding, foreign, "coordination-review:private")
    assert error.value.status_code == 403
    assert not scenario.port.calls


def test_create_review_idempotency_and_exact_legacy_byte_preservation():
    scenario = Scenario()
    review = scenario.review()
    assert scenario.review() == review
    assert scenario.port.calls == ["review"]
    assert len(review.legacy.records) == 9
    assert {value.kind for value in review.legacy.records} == {
        "binding", "operation", "effect", "plan", "plan-status", "job", "grant", "target", "snapshot",
    }
    assert review.legacy.legacy_epoch == 1
    assert review.owner_evidence.original_outcome == "unresolved"
    assert review.review_digest == content_digest(review.content())
    assert_original_unchanged(scenario)
    with pytest.raises(HTTPException) as error:
        scenario.coordination.create_review(scenario.binding, scenario.user, "review",
            scenario.review_envelope(legacy_effect_ref="effect:other"))
    assert error.value.status_code == 409


def test_builder_can_prepare_but_cannot_authorize_even_with_review_payload():
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    builder = principal(("onboarding:read", "onboarding:plan", "onboarding:approve"))
    command = envelope(CoordinationAuthorizePayload,
        {"plan_ref": plan.ref, "plan_digest": plan.plan_digest, "effect_id": "accept"},
        subject=review.ref, revision=review.revision)
    with pytest.raises(HTTPException) as error:
        scenario.coordination.authorize_acceptance(scenario.binding, builder, "builder", command)
    assert error.value.status_code == 403
    assert "authorize" not in scenario.port.calls
    assert_original_unchanged(scenario)


def test_wildcard_is_not_a_finite_owner_partition_grant():
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    wildcard = principal(("*",))
    with pytest.raises(HTTPException) as error:
        scenario.coordination.authorize_acceptance(scenario.binding, wildcard, "wildcard",
            envelope(CoordinationAuthorizePayload,
                {"plan_ref": plan.ref, "plan_digest": plan.plan_digest, "effect_id": "accept"},
                subject=review.ref, revision=review.revision))
    assert error.value.status_code == 403


def test_review_is_bound_before_plan_and_exact_authorization_after_plan():
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    assert scenario.coordination.check_plan(scenario.binding, plan, plan.effects[0],
                                           require_authorization=False) == scenario.acceptance
    with pytest.raises(HTTPException):
        scenario.coordination.check_plan(scenario.binding, plan, plan.effects[0])
    authorization = scenario.authorize(plan, review)
    assert scenario.authorize(plan, review) == authorization
    assert authorization.review_digest == review.review_digest
    assert authorization.plan_digest == plan.plan_digest
    assert scenario.coordination.check_plan(scenario.binding, plan, plan.effects[0]) == scenario.acceptance
    assert_original_unchanged(scenario)
    assert set(plan.content()) == set(scenario.old_plan.content())
    assert canonical_bytes(scenario.old_plan) == scenario.original_records[(SCOPE, "plan", scenario.old_plan.ref)]
    assert set(plan.effects[0].precondition.model_dump()) == set(
        scenario.old_plan.effects[0].precondition.model_dump())


@pytest.mark.parametrize("field,value", [
    ("source_digest", CONFIGURATION), ("current_configuration_digest", SOURCE),
    ("scope_ref", "application-environment:other"), ("plan_digest", SOURCE),
    ("owner_ref", "owner:unassigned"), ("effect_id", "other"),
])
def test_owner_grant_must_bind_exact_current_source_scope_and_plan(field, value):
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    scenario.port.grant_changes[field] = value
    before = dict(scenario.repository.records)
    with pytest.raises(HTTPException):
        scenario.authorize(plan, review)
    assert scenario.repository.records == before


def test_old_live_mutation_grant_denies_partition_even_if_owner_claims_exclusion():
    scenario = Scenario()
    live = changed(scenario.old_grant, actor(scenario.user), expires_at=datetime.now(UTC) + timedelta(minutes=3))
    scenario.repository.replace(SCOPE, "grant", live.ref, live, scenario.old_grant.revision)
    with pytest.raises(HTTPException) as error:
        scenario.review()
    assert error.value.status_code == 409
    assert not scenario.port.calls


def test_registered_resolver_cannot_use_a_new_random_or_legacy_identity():
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    scenario.service.adapters["controlled-acceptance-v2"].target_identity = (
        lambda effect, binding: target_fence_ref(OLD_IDENTITY))
    with pytest.raises(HTTPException) as error:
        scenario.coordination.check_plan(scenario.binding, plan, plan.effects[0],
                                        require_authorization=False)
    assert error.value.detail["code"] == "coordination_identity_mismatch"


@pytest.mark.parametrize("field,value", [
    ("owner_authority_current", False), ("old_dispatch_excluded", False),
    ("participating_writers_excluded", False), ("financial_obligations_preserved", False),
    ("source_digest", CONFIGURATION), ("current_configuration_digest", SOURCE),
    ("owner_grant_ref", "owner-grant:other"), ("plan_digest", SOURCE),
])
def test_current_owner_recheck_cannot_retarget_authorization(field, value):
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    scenario.port.current_changes[field] = value
    with pytest.raises(HTTPException) as error:
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert error.value.status_code == 409
    assert_original_unchanged(scenario)


def test_revocation_changes_only_new_status_and_blocks_later_intent():
    scenario = Scenario()
    _, plan, authorization = scenario.ready()
    original_authorization = scenario.repository.records[(SCOPE, AUTHORIZATION_KIND, authorization.ref)]
    revoked = scenario.revoke(authorization)
    assert revoked.state == "revoked" and revoked.revision == 2
    assert scenario.revoke(authorization) == revoked
    with pytest.raises(HTTPException):
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert scenario.repository.records[(SCOPE, AUTHORIZATION_KIND, authorization.ref)] == original_authorization
    assert_original_unchanged(scenario)


def test_exact_checks_coexist_with_unmodified_legacy_fence_and_new_intent():
    scenario = Scenario()
    _, plan, authorization = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    assert all(isinstance(value, Check) for value in checks)
    assert len({(value.scope_ref, value.kind, value.ref) for value in checks}) == len(checks)
    assert any(value.kind == STATUS_KIND and value.expected_revision == 1 for value in checks)
    assert any(value.ref == authorization.ref for value in checks)
    new_ref = target_fence_ref(scenario.acceptance.identity)
    new_fence = TargetFence(
        **header(new_ref, TARGET_SCOPE, actor(scenario.user)), target_binding_ref=effect.target_binding_ref,
        epoch=1, operation_ref=operation.ref, effect_ref=effect.ref, unresolved=True,
    )
    scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect),
                                     Write(TARGET_SCOPE, "target", new_ref, new_fence)))
    # Postclaim check-only transaction must still work; it does not release either lease.
    scenario.repository.transaction(
        scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant))
    assert_original_unchanged(scenario)
    assert scenario.repository.get(TARGET_SCOPE, "target", scenario.old_fence.ref, TargetFence).unresolved
    assert scenario.repository.get(TARGET_SCOPE, "target", new_ref, TargetFence).unresolved


def test_revocation_during_owner_readback_rolls_back_entire_new_intent():
    scenario = Scenario()
    _, plan, authorization = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    scenario.port.during_current = lambda: scenario.revoke(authorization)
    with pytest.raises(HTTPException) as error:
        checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
        scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect)))
    assert error.value.status_code == 409
    assert scenario.repository.get(SCOPE, "effect", effect.ref, EffectRecord) is None
    assert_original_unchanged(scenario)


def test_concurrent_legacy_revision_change_rolls_back_new_intent():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    changed_old = changed(scenario.old_fence, actor(scenario.user))
    scenario.repository.replace(TARGET_SCOPE, "target", changed_old.ref, changed_old,
                                scenario.old_fence.revision)
    with pytest.raises(HTTPException) as error:
        scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect)))
    assert error.value.status_code == 409
    assert scenario.repository.get(SCOPE, "effect", effect.ref, EffectRecord) is None


@pytest.mark.parametrize("kind,attribute", [
    ("operation", "old_operation"), ("grant", "old_grant"), ("effect", "old_effect"),
    ("target", "old_fence"),
])
def test_preservation_digest_detects_record_content_or_revision_change(kind, attribute):
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    record = getattr(scenario, attribute)
    update = changed(record, actor(scenario.user))
    scenario.repository.replace(record.scope_ref, kind, record.ref, update, record.revision)
    with pytest.raises(HTTPException) as error:
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert error.value.status_code == 409


@pytest.mark.parametrize("part", ["actor", "scope", "effect", "expiry", "grant-ref"])
def test_actual_execution_grant_and_intent_cannot_escape_fresh_authorization(part):
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    if part == "actor":
        grant = grant.model_copy(update={"actor_ref": "principal:other"})
    elif part == "scope":
        operation = operation.model_copy(update={"scope_ref": "application-environment:other"})
    elif part == "effect":
        effect = effect.model_copy(update={"effect_id": "another"})
    elif part == "expiry":
        grant = grant.model_copy(update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)})
    else:
        operation = operation.model_copy(update={"execution_grant_ref": "grant:foreign"})
    with pytest.raises(HTTPException):
        scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    assert_original_unchanged(scenario)


def test_source_change_and_stale_review_require_new_owner_review():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    scenario.source_digest = CONFIGURATION
    with pytest.raises(HTTPException):
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert_original_unchanged(scenario)
    scenario = Scenario()
    now = datetime.now(UTC)
    scenario.port.review_changes.update(observed_at=now - timedelta(minutes=6),
                                       expires_at=now - timedelta(minutes=1))
    with pytest.raises(HTTPException):
        scenario.review()
    assert scenario.repository.records == scenario.original_records


def test_authorization_lookup_does_not_fall_back_to_another_plan_or_digest():
    scenario = Scenario()
    _, plan, authorization = scenario.ready()
    other = plan.model_copy(update={"ref": "plan:other"})
    with pytest.raises(HTTPException):
        scenario.coordination.authorization_for_plan(scenario.binding, other)
    record = scenario.repository.get(SCOPE, AUTHORIZATION_KIND, authorization.ref,
                                     CoordinationAuthorization)
    assert record == authorization
    status_ref = authorization_status_ref(authorization.ref)
    assert (SCOPE, STATUS_KIND, status_ref) in scenario.repository.records
    assert any(key[1] == REVIEW_KIND for key in scenario.repository.records)


def test_review_denies_an_active_infrastructure_maintenance_hold():
    scenario = Scenario()
    binding = CoordinationBinding(domain="shared-infrastructure",
        security_domain_ref=scenario.binding.security_domain_ref, shared_resource_ref=OLD_IDENTITY)
    ref = target_fence_ref(binding.identity)
    hold = TargetFence(
        **header(ref, TARGET_SCOPE, actor(scenario.user)), target_binding_ref="target:shared",
        epoch=4, unresolved=True, operation_ref="operation:maintenance", effect_ref="effect:maintenance",
    )
    scenario.repository.insert(TARGET_SCOPE, "target", ref, hold)
    before = dict(scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        scenario.review()
    assert error.value.detail["code"] == "coordination_maintenance_conflict"
    assert scenario.repository.records == before


def test_concurrent_infrastructure_claim_rolls_back_acceptance_intent():
    scenario = Scenario()
    review, plan, _ = scenario.ready()
    assert review.infrastructure_fence is None
    operation, effect, grant = scenario.new_execution(plan)
    checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    ref = target_fence_ref(review.owner_evidence.infrastructure_binding.identity)
    assert Check(TARGET_SCOPE, "target", ref, None) in checks
    hold = TargetFence(
        **header(ref, TARGET_SCOPE, actor(scenario.user)), target_binding_ref="target:shared",
        epoch=1, unresolved=True, operation_ref="operation:maintenance", effect_ref="effect:maintenance",
    )
    scenario.repository.insert(TARGET_SCOPE, "target", ref, hold)
    with pytest.raises(HTTPException) as error:
        scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect)))
    assert error.value.status_code == 409
    assert scenario.repository.get(SCOPE, "effect", effect.ref, EffectRecord) is None
    assert_original_unchanged(scenario)


def test_released_infrastructure_fence_is_bound_by_digest_and_revision():
    scenario = Scenario()
    binding = CoordinationBinding(domain="shared-infrastructure",
        security_domain_ref=scenario.binding.security_domain_ref, shared_resource_ref=OLD_IDENTITY)
    ref = target_fence_ref(binding.identity)
    released = TargetFence(**header(ref, TARGET_SCOPE, actor(scenario.user)),
                           target_binding_ref="target:shared", epoch=4)
    scenario.repository.insert(TARGET_SCOPE, "target", ref, released)
    review, plan, _ = scenario.ready()
    assert review.infrastructure_fence.revision == 1
    assert review.infrastructure_fence.digest == content_digest(released)
    operation, effect, grant = scenario.new_execution(plan)
    checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    assert Check(TARGET_SCOPE, "target", ref, 1) in checks
    advanced = changed(released, actor(scenario.user), epoch=5)
    scenario.repository.replace(TARGET_SCOPE, "target", ref, advanced, released.revision)
    with pytest.raises(HTTPException):
        scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect)))
    with pytest.raises(HTTPException):
        scenario.coordination.check_authorization(scenario.binding, plan)


def test_changed_revoke_envelope_is_not_an_idempotent_replay():
    scenario = Scenario()
    _, _, authorization = scenario.ready()
    scenario.revoke(authorization)
    changed_command = scenario.revoke_command.model_copy(update={"expected_revision": 2})
    with pytest.raises(HTTPException) as error:
        scenario.coordination.revoke_authorization(scenario.binding, scenario.user,
                                                  authorization.ref, "revoke", changed_command)
    assert error.value.detail["code"] == "idempotency_conflict"


def test_checks_rollback_if_fresh_execution_grant_is_revoked_after_read():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    revoked = changed(grant, actor(scenario.user), revocation_status="revoked")
    scenario.repository.replace(SCOPE, "grant", grant.ref, revoked, grant.revision)
    with pytest.raises(HTTPException):
        scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect)))
    assert scenario.repository.get(SCOPE, "effect", effect.ref, EffectRecord) is None
    assert_original_unchanged(scenario)


def test_unknown_financial_disposition_remains_a_separate_unchanged_owner_record():
    scenario = Scenario()
    key = ("financial-owner:controlled", "ledger", "request:unlinked")
    original = canonical_bytes({"outcome": "UNKNOWN", "committed_ceiling": "0.160005",
                                "immutable_usage_outbox_present": False})
    scenario.repository.records[key] = original
    scenario.ready()
    assert scenario.repository.records[key] == original
    assert_original_unchanged(scenario)


def second_application(first):
    """Two independently scoped services sharing the same transactional store."""
    second = Scenario.__new__(Scenario)
    second.__dict__.update(first.__dict__)
    scope = "application-environment:second-production"
    second.binding = EnvironmentBinding.model_validate({
        **first.binding.model_dump(mode="json"),
        "ref": "binding:second", "scope_ref": scope, "application_ref": "application:second",
    })
    second.repository.insert(scope, "binding", second.binding.ref, second.binding)
    second.acceptance = CoordinationBinding.model_validate({
        **first.acceptance.model_dump(mode="json"),
        "scope_ref": scope, "application_ref": second.binding.application_ref,
        "workload_client_ref": "workload-client:second",
    })
    second.user = principal(scope=SCOPE + "," + scope)
    second.service = OnboardingService(first.repository)
    second.legacy_scope_ref = SCOPE
    second.owner_artifact = second.artifact("second-owner-evidence", {"preserved_old_scope": SCOPE})
    second.new_payload = second.artifact("second-new-payload", {"input": "independent-read"})
    second.port = OwnerPort(second)
    second.coordination = CoordinationService(second.service, owner_port=second.port)
    second.service.read_set_resolver = second.resolve
    second.service.adapters["controlled-acceptance-v2"] = SimpleNamespace(
        owner="controlled", adapter_ref="adapter:controlled-acceptance-v2", adapter_version="2",
        actions=frozenset(("controlled:accept",)), purposes=frozenset(("activation",)),
        destructive=False, replacement=False,
        target_identity=lambda effect, binding: target_fence_ref(second.acceptance.identity))
    second.original_records = dict(first.repository.records)
    return second


def test_two_applications_can_claim_independent_reviewed_acceptance_without_legacy_rewrite():
    first = Scenario()
    second = second_application(first)
    _, first_plan, _ = first.ready()
    second_review, second_plan, _ = second.ready()
    assert second_review.legacy.legacy_scope_ref == SCOPE
    assert first.acceptance.identity != second.acceptance.identity
    for scenario, plan in ((first, first_plan), (second, second_plan)):
        operation, effect, grant = scenario.new_execution(plan)
        checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
        fence_ref = target_fence_ref(scenario.acceptance.identity)
        fence = TargetFence(
            **header(fence_ref, TARGET_SCOPE, actor(scenario.user)), target_binding_ref=effect.target_binding_ref,
            epoch=1, operation_ref=operation.ref, effect_ref=effect.ref, unresolved=True,
        )
        scenario.repository.transaction((
            *checks, Write(scenario.binding.scope_ref, "effect", effect.ref, effect),
            Write(TARGET_SCOPE, "target", fence.ref, fence),
        ))
    assert_original_unchanged(second)
    assert first.repository.get(TARGET_SCOPE, "target", first.old_fence.ref, TargetFence) == first.old_fence


def test_cross_scope_prepare_read_and_authorize_require_both_exact_read_grants():
    first = Scenario()
    second = second_application(first)
    new_scope_only = principal(scope=second.binding.scope_ref)
    with pytest.raises(HTTPException) as error:
        second.coordination.create_review(second.binding, new_scope_only, "scope-only",
                                          second.review_envelope())
    assert error.value.status_code == 403
    assert not second.port.calls
    review = second.review()
    with pytest.raises(HTTPException) as error:
        second.coordination.get_review(second.binding, new_scope_only, review.ref)
    assert error.value.status_code == 403
    plan = second.ready_plan(review)
    command = envelope(CoordinationAuthorizePayload,
        {"plan_ref": plan.ref, "plan_digest": plan.plan_digest, "effect_id": "accept"},
        subject=review.ref, revision=review.revision)
    with pytest.raises(HTTPException) as error:
        second.coordination.authorize_acceptance(second.binding, new_scope_only, "scope-only", command)
    assert error.value.status_code == 403
    assert second.port.calls == ["review"]


def test_cross_scope_legacy_security_domain_must_match_new_binding():
    first = Scenario()
    second = second_application(first)
    other_domain = changed(first.binding, actor(first.user), security_domain_ref="security-domain:other")
    first.repository.replace(SCOPE, "binding", other_domain.ref, other_domain, first.binding.revision)
    with pytest.raises(HTTPException) as error:
        second.review()
    assert error.value.detail["code"] == "coordination_scope_mismatch"
    assert not second.port.calls


def test_current_legacy_binding_can_advance_without_reapproving_old_plan():
    first = Scenario()
    second = second_application(first)
    old_bytes = canonical_bytes(first.old_plan)
    current_binding = changed(first.binding, actor(first.user),
                              source_policy_ref="source-policy:new-reviewed-source")
    first.repository.replace(SCOPE, "binding", current_binding.ref, current_binding, first.binding.revision)
    review = second.review()
    snapshot = next(value for value in review.legacy.records if value.kind == "binding")
    assert snapshot.revision == 2
    assert snapshot.digest == content_digest(current_binding)
    assert canonical_bytes(first.repository.get(SCOPE, "plan", first.old_plan.ref, OnboardingPlan)) == old_bytes


@pytest.mark.parametrize("expires", ["owner-grant", "plan"])
def test_owner_callback_cannot_renew_permission_that_expires_during_readback(expires):
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    base = datetime.now(UTC)
    clock = [base]
    scenario.coordination.clock = lambda: clock[0]
    scenario.port.grant_changes.update(not_before=base - timedelta(seconds=1))
    if expires == "owner-grant":
        scenario.port.grant_changes["expires_at"] = base + timedelta(seconds=10)
        advance = base + timedelta(seconds=11)
    else:
        advance = plan.expires_at + timedelta(seconds=1)
    scenario.authorize(plan, review)
    scenario.port.current_changes.update(observed_at=base, expires_at=base + timedelta(minutes=5))
    scenario.port.during_current = lambda: clock.__setitem__(0, advance)
    before = dict(scenario.repository.records)
    with pytest.raises(HTTPException) as error:
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert error.value.status_code == 409
    assert scenario.repository.records == before


def test_execution_permission_expiring_during_final_record_read_denies_intent():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    operation, effect, original_grant = scenario.new_execution(plan)
    base = datetime.now(UTC)
    clock = [base]
    scenario.coordination.clock = lambda: clock[0]
    grant = changed(original_grant, actor(scenario.user),
                    not_before=base - timedelta(seconds=1), expires_at=base + timedelta(seconds=10))
    scenario.repository.replace(SCOPE, "grant", grant.ref, grant, original_grant.revision)
    scenario.port.current_changes.update(observed_at=base - timedelta(seconds=1),
                                        expires_at=base + timedelta(minutes=1))
    original_get = scenario.repository.get
    def advance_on_grant_read(scope, kind, ref, model):
        value = original_get(scope, kind, ref, model)
        if kind == "grant" and ref == grant.ref:
            clock[0] = base + timedelta(seconds=11)
        return value
    scenario.repository.get = advance_on_grant_read
    with pytest.raises(HTTPException):
        scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    assert original_get(SCOPE, "effect", effect.ref, EffectRecord) is None
    assert_original_unchanged(scenario)


def test_two_plan_attempts_on_one_canonical_acceptance_identity_have_one_epoch_winner():
    scenario = Scenario()
    review, first_plan, _ = scenario.ready()
    second_plan = scenario.plan("plan:fresh-second", scenario.planned(scenario.new_payload), review=review)
    scenario.repository.insert(SCOPE, "plan", second_plan.ref, second_plan)
    second_status = PlanStatus(
        **header("plan-status:" + second_plan.ref, SCOPE, actor(scenario.user)),
        plan_ref=second_plan.ref, plan_digest=second_plan.plan_digest)
    scenario.repository.insert(SCOPE, "plan-status", second_status.ref, second_status)
    scenario.coordination.authorize_acceptance(scenario.binding, scenario.user, "authorize-second",
        envelope(CoordinationAuthorizePayload,
            {"plan_ref": second_plan.ref, "plan_digest": second_plan.plan_digest, "effect_id": "accept"},
            subject=review.ref, revision=review.revision))
    first_operation, first_effect, first_grant = scenario.new_execution(first_plan, suffix="first")
    second_operation, second_effect, second_grant = scenario.new_execution(second_plan, suffix="second")
    first_checks = scenario.coordination.dispatch_checks(
        scenario.binding, first_plan, first_operation, first_effect, first_grant)
    second_checks = scenario.coordination.dispatch_checks(
        scenario.binding, second_plan, second_operation, second_effect, second_grant)
    ref = target_fence_ref(scenario.acceptance.identity)
    def claim(operation, effect, checks):
        fence = TargetFence(
            **header(ref, TARGET_SCOPE, actor(scenario.user)), target_binding_ref=effect.target_binding_ref,
            epoch=1, operation_ref=operation.ref, effect_ref=effect.ref, unresolved=True)
        scenario.repository.transaction((*checks, Write(SCOPE, "effect", effect.ref, effect),
                                         Write(TARGET_SCOPE, "target", ref, fence)))
    claim(first_operation, first_effect, first_checks)
    with pytest.raises(HTTPException) as error:
        claim(second_operation, second_effect, second_checks)
    assert error.value.status_code == 409
    assert scenario.repository.get(SCOPE, "effect", second_effect.ref, EffectRecord) is None
    assert_original_unchanged(scenario)


@pytest.mark.parametrize("field,value", [
    ("owner", "another"), ("adapter_ref", "adapter:unapproved"), ("adapter_version", "3"),
    ("actions", frozenset(("another:action",))), ("purposes", frozenset(("bootstrap",))),
    ("destructive", True), ("replacement", True),
])
def test_registration_changes_cannot_repurpose_an_acceptance_permission(field, value):
    scenario = Scenario()
    review = scenario.review()
    plan = scenario.ready_plan(review)
    setattr(scenario.service.adapters["controlled-acceptance-v2"], field, value)
    with pytest.raises(HTTPException):
        scenario.authorize(plan, review)
    assert "authorize" not in scenario.port.calls
    assert_original_unchanged(scenario)


def test_current_human_identity_must_not_be_expired():
    scenario = Scenario()
    expired = replace(scenario.user, identity=scenario.user.identity.model_copy(
        update={"expires_at": datetime.now(UTC) - timedelta(seconds=1)}))
    with pytest.raises(HTTPException) as error:
        scenario.coordination.create_review(scenario.binding, expired, "expired", scenario.review_envelope())
    assert error.value.status_code == 403
    assert not scenario.port.calls


def test_false_owner_flags_cannot_arrive_as_coerced_strings():
    scenario = Scenario()
    scenario.port.review_changes["classification_verified"] = "true"
    with pytest.raises(HTTPException) as error:
        scenario.review()
    assert error.value.status_code == 503
    assert scenario.repository.records == scenario.original_records


def test_same_revision_tamper_is_caught_by_preservation_content_digest():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    key = (SCOPE, "effect", scenario.old_effect.ref)
    values = scenario.old_effect.model_dump(mode="json")
    values["observed_at"] = datetime.now(UTC).isoformat()
    scenario.repository.records[key] = canonical_bytes(values)
    with pytest.raises(HTTPException) as error:
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert error.value.detail["code"] == "coordination_legacy_conflict"


@pytest.mark.parametrize("change", ["missing", "digest", "scope", "missing-artifact", "artifact-tamper"])
def test_original_activation_snapshot_requires_exact_scoped_subject_and_verified_bytes(change):
    scenario = Scenario()
    key = (SCOPE, "snapshot", scenario.old_snapshot.ref)
    if change == "missing":
        del scenario.repository.records[key]
    elif change in {"digest", "scope"}:
        values = scenario.old_snapshot.model_dump(mode="json")
        values.update({"snapshot_digest": CONFIGURATION} if change == "digest"
                      else {"scope_ref": "application-environment:foreign"})
        scenario.repository.records[key] = canonical_bytes(values)
    else:
        artifact_key = (SCOPE, scenario.old_snapshot.canonical_artifact.artifact_ref)
        if change == "missing-artifact":
            del scenario.repository.artifacts[artifact_key]
        else:
            scenario.repository.artifacts[artifact_key] = b"changed-old-source"
    with pytest.raises(HTTPException):
        scenario.review()
    assert not scenario.port.calls


def test_same_revision_original_source_snapshot_tamper_revokes_sidecar_eligibility():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    key = (SCOPE, "snapshot", scenario.old_snapshot.ref)
    values = scenario.old_snapshot.model_dump(mode="json")
    values["source_revision"] = "b" * 40
    scenario.repository.records[key] = canonical_bytes(values)
    with pytest.raises(HTTPException) as error:
        scenario.coordination.check_authorization(scenario.binding, plan)
    assert error.value.detail["code"] == "coordination_legacy_conflict"


def test_original_snapshot_cas_race_rolls_back_new_dispatch_intent():
    scenario = Scenario()
    _, plan, _ = scenario.ready()
    operation, effect, grant = scenario.new_execution(plan)
    checks = scenario.coordination.dispatch_checks(scenario.binding, plan, operation, effect, grant)
    snapshot_checks = tuple(check for check in checks if check.kind == "snapshot")
    assert snapshot_checks == (Check(SCOPE, "snapshot", scenario.old_snapshot.ref, 1),)
    snapshot = changed(scenario.old_snapshot, "actor:controlled", source_revision="b" * 40)
    scenario.repository.replace(SCOPE, "snapshot", snapshot.ref, snapshot, 1)
    with pytest.raises(HTTPException):
        scenario.repository.transaction((
            *checks, Write(SCOPE, "effect", effect.ref, effect),
        ))
    assert scenario.repository.get(SCOPE, "effect", effect.ref, EffectRecord) is None
    assert scenario.repository.get(
        TARGET_SCOPE, "target", scenario.old_fence.ref, TargetFence) == scenario.old_fence


def test_wrong_closed_owner_grant_cannot_claim_another_shared_dependency():
    scenario = Scenario()
    other = CoordinationBinding(
        domain="shared-infrastructure", security_domain_ref="security-domain:local",
        shared_resource_ref="resource:unapproved-shared-entry")
    scenario.port.review_changes["infrastructure_binding"] = other
    with pytest.raises(HTTPException):
        scenario.review()
    assert scenario.repository.records == scenario.original_records
