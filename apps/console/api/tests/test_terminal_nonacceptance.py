"""Controlled original-source recovery only; no provider or financial mutations."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from apps.console.api.tests.test_approved_application_onboarding import (
    native_fixture,
    planned_operation,
)
from aigp_console_api.onboarding.executor import TARGET_SCOPE, NonAccepted, OnboardingExecutor
from aigp_console_api.onboarding.service import header
from aigp_console_api.onboarding_contracts import (
    EffectiveBindingSnapshot,
    EffectRecord,
    ExecutionGrantRef,
    ExternalOperationRecord,
    OnboardingOperation,
    OnboardingPlan,
    PlanStatus,
    TargetFence,
    TerminalFailureRecord,
    TerminalNonAcceptanceRecord,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write
from aigp_console_api.providers.aws.application_onboarding import RetainedNonAcceptanceReader


def controlled_reader(snapshot, calls, *, updates=None, after=None):
    def read(context):
        calls.append(context)
        operation, effect, plan = context["operation"], context["effect"], context["plan"]
        now = datetime.now(UTC)
        value = dict(
            schema_version="aigp.acceptance-terminal-nonacceptance.v1",
            disposition="acceptance_not_established", native_outcome="succeeded", accounting_status="settled",
            scope_ref=effect["scope_ref"], operation_ref=operation["ref"], effect_ref=effect["ref"],
            plan_ref=plan["ref"], plan_digest=plan["plan_digest"], command_digest=operation["command_digest"],
            snapshot_ref=snapshot.ref, snapshot_digest=snapshot.snapshot_digest,
            source_subject_ref=context["source_subject_ref"], source_revision=snapshot.source_revision,
            sdk_release_ref=snapshot.sdk_release_ref,
            snapshot_configuration_digest=snapshot.configuration_digest,
            recovery_reader_digest=context["recovery_reader_digest"],
            recovery_configuration_digest=context["recovery_configuration_digest"],
            target_binding_ref=effect["target_binding_ref"], target_epoch=effect["target_epoch"],
            desired_postcondition_digest=effect["desired_postcondition_digest"],
            owner=effect["owner"], adapter_ref=effect["adapter_ref"], adapter_version=effect["adapter_version"],
            native_operation_ref="native:original-successful-dispatch",
            captured_response_digest=content_digest({}), reason_code="acceptance_delivery_unverifiable",
            source="controlled-independent-original-reader", observed_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=120)).isoformat(), dispatch_quiescent=True,
            accounting_obligations_resolved=True, pending_delivery_obligations_preserved=True,
            evidence={"immutable_response_digest": content_digest({}),
                      "original_native_outcome": "success", "accounting_status": "settled",
                      "pending_usage_delivery": "preserved"},
        )
        value.update(updates or {})
        if after:
            after()
        return value
    return read


def prepared(*, updates=None):
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture()
    binding = bindings[0]
    descriptor = composition.entry(binding)["descriptors"]["approved-native"]
    descriptor["start"] = lambda _: {"state": "uncertain", "reason_code": "captured_output_unverifiable"}
    operation = planned_operation(service, repo, user, composition, binding, sources[0], purpose="activation")
    executor = OnboardingExecutor(service)
    operation = executor.run(binding.scope_ref, operation.ref)
    assert operation.state == "reconciliation_required"
    plan = service.record(binding, "plan", operation.plan_ref, OnboardingPlan)
    snapshot = repo.get(binding.scope_ref, "snapshot", plan.subject.snapshot_ref, EffectiveBindingSnapshot)
    calls = []
    approved = composition.entry(binding)["approved"]
    selection = RetainedNonAcceptanceReader(
        binding.scope_ref, snapshot.ref, snapshot.snapshot_digest, sources[0][1].source_subject_ref,
        snapshot.source_revision,
        snapshot.sdk_release_ref, snapshot.configuration_digest, content_digest("controlled-original-reader"),
        approved.configuration_digest,
        approved.configuration, controlled_reader(snapshot, calls, updates=updates),
    )
    composition.retained_recovery_readers = (selection,)
    return service, repo, user, composition, binding, factory, executor, operation, plan, snapshot, calls


def reconcile(value):
    service, _, _, _, binding, _, executor, operation, *_ = value
    return executor.reconcile(binding.scope_ref, operation.ref, expected_revision=operation.revision)


def test_known_native_success_terminalizes_nonacceptance_without_provider_failure_or_admission():
    value = prepared()
    service, repo, user, composition, binding, factory, _, operation, plan, _, calls = value
    before = service.summary(binding)["admission"]
    old = TargetFence(**header("target-fence:unrelated-original", TARGET_SCOPE, "owner:old"),
        target_binding_ref="gateway:old-global", epoch=1, operation_ref="operation:old-unknown",
        effect_ref="effect:old-unknown", unresolved=True)
    repo.insert(TARGET_SCOPE, "target", old.ref, old)
    result = reconcile(value)
    assert result.state == "failed" and result.failure_code == "acceptance_delivery_unverifiable"
    effect = repo.get(binding.scope_ref, "effect", operation.effect_refs[0], EffectRecord)
    assert effect.terminal_disposition == "acceptance_not_established"
    assert effect.postcondition_digest is None and effect.verification_refs == ()
    proof = repo.get(binding.scope_ref, "terminal-nonacceptance",
                     effect.failure_verification_ref, TerminalNonAcceptanceRecord)
    assert proof.observation.native_outcome == "succeeded"
    assert proof.observation.sdk_release_ref == calls[0]["sdk_release_ref"]
    assert calls[0]["approved_config"] == composition.entry(binding)["approved"].configuration
    assert service.summary(binding)["admission"] == before
    assert repo.get(TARGET_SCOPE, "target", old.ref, TargetFence) == old
    fence = next(row for row in repo.list(TARGET_SCOPE, "target", TargetFence) if row.ref != old.ref)
    assert fence.epoch == 1 and not fence.unresolved and fence.operation_ref is None
    status = repo.get(binding.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
    assert status.state == "invalidated" and status.invalidated_reason_code == "acceptance_not_established"
    assert not repo.list(binding.scope_ref, "terminal-failure", TerminalFailureRecord)
    assert service.artifact(binding, proof.evidence_artifact.artifact_ref, user)
    assert factory.reads == []  # No successful verification is borrowed.


@pytest.mark.parametrize("updates", [
    {"native_outcome": "failed"}, {"native_outcome": "unknown"}, {"accounting_status": "pending"},
    {"operation_ref": "operation:foreign"}, {"effect_ref": "effect:foreign"},
    {"plan_digest": "sha256:" + "0" * 64}, {"target_epoch": 2},
    {"source_subject_ref": "source:new-041"}, {"sdk_release_ref": "sdk:new-041"},
    {"source_revision": "new-source"}, {"snapshot_configuration_digest": "sha256:" + "0" * 64},
    {"target_binding_ref": "target:foreign"}, {"command_digest": "sha256:" + "0" * 64},
    {"desired_postcondition_digest": "sha256:" + "0" * 64},
    {"reason_code": "provider_failed"},
    {"snapshot_digest": "sha256:" + "0" * 64}, {"accounting_obligations_resolved": False},
    {"dispatch_quiescent": False}, {"pending_delivery_obligations_preserved": False},
    {"accounting_obligations_resolved": 1}, {"unknown_field": True},
    {"expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()},
    {"evidence": {"client_secret": "controlled-forbidden"}},
])
def test_invalid_partial_foreign_or_stale_resolution_keeps_current_claim(updates):
    value = prepared(updates=updates)
    _, repo, _, _, binding, _, _, operation, *_ = value
    before = repo.list(TARGET_SCOPE, "target", TargetFence)
    result = reconcile(value)
    assert result.state == "reconciliation_required"
    assert repo.list(TARGET_SCOPE, "target", TargetFence) == before
    assert not repo.list(binding.scope_ref, "terminal-nonacceptance", TerminalNonAcceptanceRecord)
    assert repo.get(binding.scope_ref, "effect", operation.effect_refs[0], EffectRecord).state == "uncertain"


def test_expired_mutation_grant_allows_current_recovery_read_but_never_activation():
    value = prepared()
    service, repo, _, _, binding, _, _, operation, *_ = value
    grant = repo.get(binding.scope_ref, "grant", operation.execution_grant_ref, ExecutionGrantRef)
    expired = changed(grant, "owner:controlled", expires_at=datetime.now(UTC) - timedelta(seconds=1),
                      revocation_status="revoked")
    repo.replace(binding.scope_ref, "grant", grant.ref, expired, grant.revision)
    before = service.summary(binding)["admission"]
    assert reconcile(value).state == "failed"
    assert service.summary(binding)["admission"] == before
    assert repo.get(binding.scope_ref, "grant", grant.ref, ExecutionGrantRef) == expired


def test_retained_reader_never_receives_a_new_current_configuration():
    value = prepared()
    _, _, _, composition, binding, _, _, _, _, _, calls = value
    entry = composition.entry(binding)
    original = entry["approved"].configuration
    entry["approved"] = entry["approved"].model_copy(update={
        "configuration": {"sdk_release_ref": "sdk:new-041", "replacement": True},
        "configuration_digest": content_digest({"replacement": True}),
    })
    assert reconcile(value).state == "failed"
    assert calls[0]["approved_config"] == original


def test_selection_mutation_during_readback_fails_closed():
    value = prepared()
    _, _, _, composition, _, _, _, _, _, snapshot, calls = value
    selection = composition.retained_recovery_readers[0]
    composition.retained_recovery_readers = (replace(selection, reader=controlled_reader(
        snapshot, calls, after=lambda: selection.approved_configuration.update(replacement="new-041"))),)
    assert reconcile(value).state == "reconciliation_required"


def test_guarded_resolution_requires_preservation_checks_and_rejects_writes():
    for guard in (object(), type("Guard", (), {"nonacceptance_checks": lambda *_: (
        Write("foreign", "target", "foreign", "forbidden"),)})()):
        value = prepared()
        service, _, _, _, _, _, *_ = value
        service.adapters["approved-native"] = replace(service.adapters["approved-native"],
                                                      coordination_guard=guard)
        assert reconcile(value).state == "reconciliation_required"


def test_final_cas_preserves_concurrently_changed_unrelated_claim():
    value = prepared()
    service, repo, _, _, binding, _, _, _, _, _, _ = value
    old = TargetFence(**header("target-fence:old", TARGET_SCOPE, "owner:old"),
        target_binding_ref="gateway:old", epoch=1, operation_ref="operation:old",
        effect_ref="effect:old", unresolved=True)
    repo.insert(TARGET_SCOPE, "target", old.ref, old)
    class Guard:
        def nonacceptance_checks(self, *_):
            return (Check(TARGET_SCOPE, "target", old.ref, old.revision),)
    service.adapters["approved-native"] = replace(service.adapters["approved-native"],
                                                  coordination_guard=Guard())
    authorize = service.authority.authorize
    calls = 0
    def authority(*args, **kwargs):
        nonlocal calls
        calls += 1
        authorize(*args, **kwargs)
        if calls == 3:
            repo.replace(TARGET_SCOPE, "target", old.ref,
                         changed(old, "owner:old", epoch=2), old.revision)
    service.authority.authorize = authority
    with pytest.raises(HTTPException):
        reconcile(value)
    assert repo.list(binding.scope_ref, "terminal-nonacceptance", TerminalNonAcceptanceRecord) == []
    assert repo.get(TARGET_SCOPE, "target", old.ref, TargetFence).epoch == 2
    current = next(row for row in repo.list(TARGET_SCOPE, "target", TargetFence) if row.ref != old.ref)
    assert current.unresolved and current.epoch == 1


def test_nonacceptance_reason_domain_and_historical_effect_serialization():
    for reason in ("provider_failed", None, "acceptance_contains secret", ""):
        with pytest.raises(ValueError):
            NonAccepted(reason)
    value = prepared()
    _, repo, _, _, binding, _, _, operation, *_ = value
    effect = repo.get(binding.scope_ref, "effect", operation.effect_refs[0], EffectRecord)
    assert "terminal_disposition" not in effect.model_dump(mode="json")
    # This is the actual stored historical wire, not a re-created fixture with
    # the new optional field. Decode/dump must keep the preservation hash.
    before = repo.records[(binding.scope_ref, "effect", effect.ref)]
    assert canonical_bytes(EffectRecord.model_validate_json(before)) == before
    before_operation = repo.records[(binding.scope_ref, "operation", operation.ref)]
    assert canonical_bytes(OnboardingOperation.model_validate_json(before_operation)) == before_operation


def test_legacy_preservation_snapshot_digest_and_all_raw_records_are_unchanged_by_decode():
    from apps.console.api.tests.test_onboarding_coordination import OLD_IDENTITY, Scenario
    scenario = Scenario()
    before = dict(scenario.repository.records)
    legacy = scenario.coordination._legacy(
        scenario.binding, scenario.old_operation.ref, scenario.old_effect.ref, OLD_IDENTITY)
    effect_fence = next(row for row in legacy.records if row.kind == "effect")
    raw_effect = before[(effect_fence.scope_ref, effect_fence.kind, effect_fence.ref)]
    decoded = EffectRecord.model_validate_json(raw_effect)
    assert effect_fence.digest == content_digest(decoded)
    assert canonical_bytes(decoded) == raw_effect
    assert scenario.coordination._legacy(
        scenario.binding, scenario.old_operation.ref, scenario.old_effect.ref, OLD_IDENTITY
    ).digest == legacy.digest
    assert scenario.repository.records == before


@pytest.mark.parametrize("kind", ["binding", "snapshot", "plan", "plan-status", "effect", "operation", "grant", "target"])
def test_final_transaction_rejects_current_record_revision_races_without_partial_disposition(kind):
    value = prepared()
    _, repo, _, _, binding, _, _, operation, plan, snapshot, _ = value
    refs = {
        "binding": binding.ref, "snapshot": snapshot.ref, "plan": plan.ref,
        "plan-status": "plan-status:" + plan.ref, "effect": operation.effect_refs[0],
        "operation": operation.ref, "grant": operation.execution_grant_ref,
        "target": repo.list(TARGET_SCOPE, "target", TargetFence)[0].ref,
    }
    models = {
        "binding": type(binding), "snapshot": EffectiveBindingSnapshot, "plan": OnboardingPlan,
        "plan-status": PlanStatus, "effect": EffectRecord, "operation": OnboardingOperation,
        "grant": ExecutionGrantRef, "target": TargetFence,
    }
    transaction, intercepted = repo.transaction, False
    def race(actions):
        nonlocal intercepted
        if not intercepted and any(isinstance(v, Write) and v.kind == "terminal-nonacceptance" for v in actions):
            intercepted = True
            scope = TARGET_SCOPE if kind == "target" else binding.scope_ref
            current = repo.get(scope, kind, refs[kind], models[kind])
            transaction((Write(scope, kind, current.ref, changed(current, "actor:concurrent"),
                               current.revision),))
        return transaction(actions)
    repo.transaction = race
    with pytest.raises(HTTPException):
        reconcile(value)
    assert intercepted
    assert not repo.list(binding.scope_ref, "terminal-nonacceptance", TerminalNonAcceptanceRecord)
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
    assert repo.get(binding.scope_ref, "effect", operation.effect_refs[0], EffectRecord).terminal_disposition is None


def test_current_read_permission_revocation_after_independent_proof_keeps_claim():
    value = prepared()
    service, repo, _, _, binding, _, _, _, *_ = value
    authorize, calls = service.authority.authorize, 0
    def authority(*args, **kwargs):
        nonlocal calls
        calls += 1
        authorize(*args, **kwargs)
        if calls == 3:
            raise HTTPException(403, "Current recovery read identity revoked")
    service.authority.authorize = authority
    assert reconcile(value).state == "reconciliation_required"
    assert not repo.list(binding.scope_ref, "terminal-nonacceptance", TerminalNonAcceptanceRecord)
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved


@pytest.mark.parametrize("matching", [True, False])
def test_original_external_native_handle_is_successful_but_acceptance_remains_unestablished(matching):
    value = prepared(updates={"native_operation_ref": "native:original-successful-dispatch"})
    _, repo, _, _, binding, _, _, operation, _, _, _ = value
    effect = repo.get(binding.scope_ref, "effect", operation.effect_refs[0], EffectRecord)
    external = ExternalOperationRecord(
        **header("external:controlled-original", binding.scope_ref, "owner:controlled"),
        effect_ref=effect.ref, provider_profile_ref="profile:controlled",
        external_operation_ref="native:original-successful-dispatch" if matching else "native:foreign",
        request_digest=operation.command_digest, poll_policy_ref="poll:controlled",
    )
    repo.insert(binding.scope_ref, "external", external.ref, external)
    repo.replace(binding.scope_ref, "effect", effect.ref, changed(
        effect, "owner:controlled", state="waiting_provider", provider_operation_ref=external.ref),
        effect.revision)
    result = reconcile(value)
    assert result.state == ("failed" if matching else "reconciliation_required")
    after = repo.get(binding.scope_ref, "external", external.ref, ExternalOperationRecord)
    assert after.terminal_outcome == ("succeeded" if matching else None)
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved is not matching


def test_retained_recovery_missing_or_foreign_selection_never_calls_reader():
    for mode in ("missing", "foreign"):
        value = prepared()
        _, repo, _, composition, binding, _, _, _, _, _, calls = value
        selection = composition.retained_recovery_readers[0]
        composition.entry(binding)["descriptors"]["approved-native"]["reconcile"] = lambda _: {
            "state": "uncertain", "reason_code": "captured_output_unverifiable"}
        composition.retained_recovery_readers = () if mode == "missing" else (
            replace(selection, snapshot_digest="sha256:" + "0" * 64),)
        if mode == "foreign":
            with pytest.raises(ValueError):
                reconcile(value)
        else:
            assert reconcile(value).state == "reconciliation_required"
        assert calls == []
        assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
        assert not repo.list(binding.scope_ref, "terminal-nonacceptance", TerminalNonAcceptanceRecord)


def test_proof_expiry_during_final_authority_check_prevents_release(monkeypatch):
    from aigp_console_api.onboarding import executor as executor_module
    value = prepared()
    service, repo, _, _, binding, _, _, _, _, _, calls = value
    authorize, count = service.authority.authorize, 0
    def authority(*args, **kwargs):
        nonlocal count
        count += 1
        authorize(*args, **kwargs)
        if count == 3:
            expired = datetime.now(UTC) + timedelta(seconds=121)
            monkeypatch.setattr(executor_module, "datetime", SimpleNamespace(now=lambda _: expired))
    service.authority.authorize = authority
    assert reconcile(value).state == "reconciliation_required"
    assert len(calls) == 1
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
    assert not repo.list(binding.scope_ref, "terminal-nonacceptance", TerminalNonAcceptanceRecord)
