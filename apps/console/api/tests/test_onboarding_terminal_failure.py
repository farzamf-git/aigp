"""Controlled terminal failure proofs; no native provider or financial writes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from fastapi import HTTPException

from apps.console.api.tests.test_onboarding_lifecycle import SCOPE, prepared_operation
from aigp_console_api.onboarding.executor import (
    TARGET_SCOPE,
    Failed,
    OnboardingExecutor,
    Started,
    Uncertain,
)
from aigp_console_api.onboarding.service import header
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    ArtifactRef,
    EffectRecord,
    ExecutionGrantRef,
    ExternalOperationRecord,
    OnboardingOperation,
    PlanStatus,
    TargetFence,
    TerminalFailureObservation,
    TerminalFailureRecord,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write


def failure_reader(repository, *, updates=None, missing_artifact=False, altered_envelope=False):
    def read(context):
        effect, operation, plan = context.effect, context.operation, context.plan
        now = datetime.now(UTC)
        values = dict(
            schema_version="aigp.provider-terminal-failure.v1",
            scope_ref=effect.scope_ref, operation_ref=operation.ref, effect_ref=effect.ref,
            plan_ref=plan.ref, plan_digest=plan.plan_digest, command_digest=operation.command_digest,
            target_binding_ref=effect.target_binding_ref, target_epoch=effect.target_epoch,
            desired_postcondition_digest=effect.desired_postcondition_digest, owner=effect.owner,
            adapter_ref=effect.adapter_ref, adapter_version=effect.adapter_version,
            native_operation_ref="native:controlled-original-request", reason_code="provider_denied",
            source="controlled-independent-owner", observed_at=now, expires_at=now + timedelta(seconds=120),
            owner_obligations_resolved=True, accounting_obligations_resolved=True,
        )
        values.update(updates(context) if callable(updates) else updates or {})
        observation = TerminalFailureObservation.model_validate(values)
        envelope_observation = observation.model_dump(mode="json")
        if altered_envelope:
            envelope_observation["native_operation_ref"] = "native:another-request"
        content = canonical_bytes({"observation": envelope_observation, "evidence": {
            "original_request_ref": "native:controlled-original-request",
            "owner_resolution_ref": "owner-resolution:controlled",
            "accounting_resolution_ref": "accounting-resolution:controlled",
            "observed_actual_amount": "5",
        }})
        artifact = ArtifactRef(
            artifact_ref="artifact:failure:" + content_digest(content.hex())[7:],
            digest=content_digest({"observation": envelope_observation, "evidence": {
                "original_request_ref": "native:controlled-original-request",
                "owner_resolution_ref": "owner-resolution:controlled",
                "accounting_resolution_ref": "accounting-resolution:controlled",
                "observed_actual_amount": "5",
            }}),
            size_bytes=len(content), media_type="application/json",
            schema_ref="schema:provider-terminal-failure-evidence@v1", publisher_ref="owner:controlled",
        )
        if not missing_artifact:
            repository.put_artifact(effect.scope_ref, artifact, content)
        return TerminalFailureRecord(
            **header("failure:controlled:" + artifact.digest[7:], effect.scope_ref, "owner:controlled"),
            observation=observation, evidence_artifact=artifact,
        )
    return read


def fixture_with_failure(**kwargs):
    service, repo, user, binding, operation, adapter, authority, command = prepared_operation(
        adapter_result=Failed("provider_denied"))
    adapter.read_back_failure = failure_reader(repo, **kwargs)
    return service, repo, user, binding, operation, adapter, authority, command


def test_known_failure_closes_atomically_without_admission_budget_or_grant_mutation():
    service, repo, _, binding, operation, adapter, _, _ = fixture_with_failure()
    admission = service.summary(binding)["admission"]
    grant = repo.get(SCOPE, "grant", operation.execution_grant_ref, ExecutionGrantRef)
    budget_key = (SCOPE, "consumer-budget", "reservation:controlled")
    repo.records[budget_key] = b'{"reserved":"17","settled":"5"}'
    budget = repo.records[budget_key]
    executor = OnboardingExecutor(service)
    failed = executor.run(SCOPE, operation.ref)
    assert failed.state == "failed" and failed.failure_code == "provider_denied"
    assert adapter.starts == 1
    effect = repo.get(SCOPE, "effect", failed.effect_refs[0], EffectRecord)
    assert effect.state == "failed" and effect.target_epoch == 1
    assert effect.postcondition_digest is None and effect.verification_refs == ()
    assert effect.failure_verification_ref and effect.failure_evidence_artifact
    proof = repo.get(SCOPE, "terminal-failure", effect.failure_verification_ref, TerminalFailureRecord)
    assert proof.observation.native_operation_ref == "native:controlled-original-request"
    fence = repo.list(TARGET_SCOPE, "target", TargetFence)[0]
    assert fence.epoch == 1 and not fence.unresolved
    assert fence.operation_ref is None and fence.effect_ref is None
    status = repo.get(SCOPE, "plan-status", "plan-status:" + failed.plan_ref, PlanStatus)
    assert status.state == "invalidated" and status.invalidated_reason_code == "provider_terminal_failure"
    assert service.summary(binding)["admission"] == admission
    assert repo.get(SCOPE, "grant", operation.execution_grant_ref, ExecutionGrantRef) == grant
    assert repo.records[budget_key] == budget
    assert executor.reconcile(SCOPE, failed.ref, expected_revision=failed.revision) == failed
    assert executor.run(SCOPE, failed.ref) == failed and adapter.starts == 1


@pytest.mark.parametrize("updates", [
    {"scope_ref": "scope:foreign"}, {"operation_ref": "operation:foreign"},
    {"effect_ref": "effect:foreign"}, {"plan_ref": "plan:foreign"},
    {"plan_digest": "sha256:" + "f" * 64}, {"command_digest": "sha256:" + "f" * 64},
    {"target_binding_ref": "target:foreign"}, {"target_epoch": 2},
    {"desired_postcondition_digest": "sha256:" + "f" * 64},
    {"owner": "foreign"}, {"adapter_ref": "adapter:foreign"}, {"adapter_version": "99"},
    {"reason_code": "unrelated_failure"}, {"owner_obligations_resolved": False},
    {"accounting_obligations_resolved": False}, {"owner_obligations_resolved": "true"},
    {"accounting_obligations_resolved": 1}, {"unexpected": "value"},
    lambda _: {"observed_at": datetime.now(UTC) - timedelta(seconds=400),
               "expires_at": datetime.now(UTC) - timedelta(seconds=300)},
    lambda c: {"observed_at": c.effect.dispatch_at - timedelta(seconds=1)},
    lambda _: {"observed_at": datetime.now(UTC) + timedelta(seconds=30)},
    lambda _: {"expires_at": datetime.now(UTC) + timedelta(seconds=ORDINARY_WORKFLOW_WINDOW_SECONDS + 60)},
])
def test_incomplete_wrong_or_stale_failure_remains_uncertain_and_fenced(updates):
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure(updates=updates)
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == "reconciliation_required"
    assert result.failure_code == "independent_failure_resolution_unavailable"
    effect = repo.get(SCOPE, "effect", result.effect_refs[0], EffectRecord)
    assert effect.state == "uncertain" and effect.failure_verification_ref is None
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
    assert repo.list(SCOPE, "terminal-failure", TerminalFailureRecord) == []
    assert adapter.starts == 1


@pytest.mark.parametrize("case", ["no_hook", "no_proof", "normal_failed_check", "missing_artifact", "altered_envelope"])
def test_existing_failed_success_check_and_missing_failure_proof_never_release(case):
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure(
        missing_artifact=case == "missing_artifact", altered_envelope=case == "altered_envelope")
    if case == "no_hook":
        del adapter.read_back_failure
    elif case == "no_proof":
        adapter.read_back_failure = lambda _: None
    elif case == "normal_failed_check":
        adapter.read_back_failure = lambda context: adapter.read_back(context)[0].model_copy(
            update={"outcome": "failed"})
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == "reconciliation_required"
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
    assert adapter.starts == 1


def test_expired_revoked_mutation_grant_permits_only_current_read_resolution():
    service, repo, _, _, operation, adapter, authority, _ = fixture_with_failure()
    adapter.result = Uncertain("lost_response")
    executor = OnboardingExecutor(service)
    uncertain = executor.run(SCOPE, operation.ref)
    grant = repo.get(SCOPE, "grant", operation.execution_grant_ref, ExecutionGrantRef)
    revoked = changed(grant, "owner:controlled", revocation_status="revoked",
                      expires_at=datetime.now(UTC) - timedelta(seconds=1))
    repo.replace(SCOPE, "grant", grant.ref, revoked, grant.revision)
    authority.revoked = True
    adapter.reconcile = lambda _: Failed("provider_denied")
    failed = executor.reconcile(SCOPE, uncertain.ref, expected_revision=uncertain.revision)
    assert failed.state == "failed" and adapter.starts == 1
    assert repo.get(SCOPE, "grant", grant.ref, ExecutionGrantRef) == revoked


@pytest.mark.parametrize("tamper", ["status", "fence", "read_authority"])
def test_changed_plan_target_or_read_authority_cannot_close(tamper):
    service, repo, _, _, operation, adapter, authority, _ = fixture_with_failure()
    adapter.result = Uncertain("lost_response")
    executor = OnboardingExecutor(service)
    uncertain = executor.run(SCOPE, operation.ref)
    if tamper == "status":
        status = repo.get(SCOPE, "plan-status", "plan-status:" + operation.plan_ref, PlanStatus)
        repo.replace(SCOPE, "plan-status", status.ref, changed(status, "controlled", plan_ref="plan:foreign"),
                     status.revision)
    elif tamper == "fence":
        fence = repo.list(TARGET_SCOPE, "target", TargetFence)[0]
        repo.replace(TARGET_SCOPE, "target", fence.ref,
                     changed(fence, "controlled", epoch=fence.epoch + 1), fence.revision)
    else:
        authority.authorize = lambda *args, **kwargs: (_ for _ in ()).throw(HTTPException(403, "denied"))
    adapter.reconcile = lambda _: Failed("provider_denied")
    if tamper in {"fence", "read_authority"}:
        with pytest.raises(HTTPException):
            executor.reconcile(SCOPE, uncertain.ref, expected_revision=uncertain.revision)
    else:
        result = executor.reconcile(SCOPE, uncertain.ref, expected_revision=uncertain.revision)
        assert result.state == "reconciliation_required"
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved and adapter.starts == 1


@pytest.mark.parametrize("winner", ["operation", "other_intent"])
def test_failure_closure_cas_loses_to_concurrent_work_without_partial_release(winner):
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure()
    if winner == "other_intent":
        service, repo, _, _, operation, adapter, _, _ = prepared_operation(
            adapter_result=Failed("provider_denied"), effect_count=2)
        adapter.read_back_failure = failure_reader(repo)
    transaction, intercepted = repo.transaction, False

    def race(writes):
        nonlocal intercepted
        if not intercepted and any(isinstance(w, Write) and w.kind == "terminal-failure" for w in writes):
            intercepted = True
            current = repo.get(SCOPE, "operation", operation.ref, OnboardingOperation)
            if winner == "operation":
                replacement = changed(current, "concurrent", state="reconciliation_required")
                transaction((Write(SCOPE, "operation", current.ref, replacement, current.revision),))
            else:
                first = repo.get(SCOPE, "effect", operation.effect_refs[0], EffectRecord)
                other = first.model_copy(update={"ref": operation.effect_refs[1], "effect_id": "owned-setting-1"})
                transaction((Check(SCOPE, "operation", current.ref, current.revision),
                             Write(SCOPE, "effect", other.ref, other)))
        return transaction(writes)

    repo.transaction = race
    with pytest.raises(HTTPException):
        OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert repo.list(SCOPE, "terminal-failure", TerminalFailureRecord) == []
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
    assert adapter.starts == 1


@pytest.mark.parametrize("reason", ["", "error with payload", "x" * 129, None])
def test_failed_signal_requires_bounded_content_free_reason(reason):
    with pytest.raises(ValueError):
        Failed(reason)


@pytest.mark.parametrize("correct_handle", [True, False])
def test_failure_poll_must_resolve_the_original_external_handle(correct_handle):
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure(updates={
        "native_operation_ref": "native:original" if correct_handle else "native:foreign"})
    adapter.result = Started("native:original", "provider:controlled", "poll:controlled")
    adapter.poll = lambda *_: Failed("provider_denied")
    executor = OnboardingExecutor(service)
    waiting = executor.run(SCOPE, operation.ref)
    before = repo.list(SCOPE, "external", ExternalOperationRecord)[0]
    result = executor.reconcile(SCOPE, waiting.ref, expected_revision=waiting.revision)
    assert result.state == ("failed" if correct_handle else "reconciliation_required")
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved is not correct_handle
    assert adapter.starts == 1
    after = repo.get(SCOPE, "external", before.ref, ExternalOperationRecord)
    assert after.terminal_outcome == ("failed" if correct_handle else None)
    assert after.model_dump(exclude={"revision", "updated_at", "updated_by_ref", "terminal_outcome"}) == before.model_dump(
        exclude={"revision", "updated_at", "updated_by_ref", "terminal_outcome"})


def test_existing_successful_native_handle_is_not_overwritten_by_failure_claim():
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure(updates={
        "native_operation_ref": "native:original"})
    adapter.result = Started("native:original", "provider:controlled", "poll:controlled")
    adapter.poll = lambda *_: Failed("provider_denied")
    executor = OnboardingExecutor(service)
    waiting = executor.run(SCOPE, operation.ref)
    external = repo.list(SCOPE, "external", ExternalOperationRecord)[0]
    succeeded = changed(external, "controlled", terminal_outcome="succeeded")
    repo.replace(SCOPE, "external", external.ref, succeeded, external.revision)
    result = executor.reconcile(SCOPE, waiting.ref, expected_revision=waiting.revision)
    assert result.state == "reconciliation_required"
    assert repo.get(SCOPE, "external", external.ref, ExternalOperationRecord) == succeeded
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved


def test_concurrent_native_handle_revision_change_rolls_back_failure_closure():
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure(updates={
        "native_operation_ref": "native:original"})
    adapter.result = Started("native:original", "provider:controlled", "poll:controlled")
    adapter.poll = lambda *_: Failed("provider_denied")
    executor = OnboardingExecutor(service)
    waiting = executor.run(SCOPE, operation.ref)
    transaction, intercepted = repo.transaction, False

    def race(writes):
        nonlocal intercepted
        if not intercepted and any(isinstance(w, Write) and w.kind == "terminal-failure" for w in writes):
            intercepted = True
            external = repo.list(SCOPE, "external", ExternalOperationRecord)[0]
            transaction((Write(SCOPE, "external", external.ref,
                               changed(external, "concurrent", terminal_outcome="unavailable"),
                               external.revision),))
        return transaction(writes)

    repo.transaction = race
    with pytest.raises(HTTPException) as rejected:
        executor.reconcile(SCOPE, waiting.ref, expected_revision=waiting.revision)
    assert rejected.value.status_code == 409
    assert repo.get(SCOPE, "operation", waiting.ref, OnboardingOperation) == waiting
    assert repo.list(SCOPE, "terminal-failure", TerminalFailureRecord) == []
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved


def test_native_handle_failure_resolution_counts_eighth_write_in_atomic_bound():
    service, repo, _, _, operation, adapter, _, _ = prepared_operation(
        adapter_result=Started("native:original", "provider:controlled", "poll:controlled"), effect_count=94)
    adapter.read_back_failure = failure_reader(repo, updates={"native_operation_ref": "native:original"})
    adapter.poll = lambda *_: Failed("provider_denied")
    executor = OnboardingExecutor(service)
    waiting = executor.run(SCOPE, operation.ref)
    result = executor.reconcile(SCOPE, waiting.ref, expected_revision=waiting.revision)
    assert result.state == "reconciliation_required"
    assert repo.list(TARGET_SCOPE, "target", TargetFence)[0].unresolved
    assert repo.list(SCOPE, "external", ExternalOperationRecord)[0].terminal_outcome is None


@pytest.mark.parametrize("effect_count", [94, 95])
def test_failure_resolution_checks_all_other_effects_within_one_transaction(effect_count):
    service, repo, _, _, operation, adapter, _, _ = prepared_operation(
        adapter_result=Failed("provider_denied"), effect_count=effect_count)
    adapter.read_back_failure = failure_reader(repo)
    result = OnboardingExecutor(service).run(SCOPE, operation.ref)
    assert result.state == ("failed" if effect_count == 94 else "reconciliation_required")
    assert len(repo.list(SCOPE, "effect", EffectRecord)) == 1
    assert adapter.starts == 1


def test_two_independent_failure_reconciliations_have_one_terminal_cas_winner():
    service, repo, _, _, operation, adapter, _, _ = fixture_with_failure()
    adapter.result = Uncertain("lost_response")
    executor = OnboardingExecutor(service)
    uncertain = executor.run(SCOPE, operation.ref)
    barrier, read = Barrier(2), adapter.read_back_failure

    def simultaneous_proof(context):
        proof = read(context)
        barrier.wait(timeout=5)
        return proof

    adapter.read_back_failure = simultaneous_proof
    adapter.reconcile = lambda _: Failed("provider_denied")

    def reconcile():
        try:
            return executor.reconcile(SCOPE, uncertain.ref, expected_revision=uncertain.revision).state
        except HTTPException as error:
            assert error.status_code == 409
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: reconcile(), range(2)))
    assert sorted(results) == ["conflict", "failed"]
    assert len(repo.list(SCOPE, "terminal-failure", TerminalFailureRecord)) == 1
    fence = repo.list(TARGET_SCOPE, "target", TargetFence)[0]
    assert fence.epoch == 1 and not fence.unresolved and adapter.starts == 1
