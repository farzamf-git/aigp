"""Controlled signed resolution of known settlement, never business acceptance."""

import base64
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

from agentic_harness.governance.finops import CostReservation
from apps.console.api.tests import test_native_budget_transition as budget_tests
from apps.console.api.tests.test_approved_application_onboarding import store
from apps.console.api.tests.test_native_coordination_owner import (
    GATEWAY,
    OWNER_KEY,
    NativeOwnerFixture,
)
from apps.console.api.tests.test_onboarding_coordination import (
    SCOPE,
    assert_original_unchanged,
    envelope,
)
from aigp_console_api.onboarding.attestations import dsse_pae
from aigp_console_api.onboarding.coordination import (
    DISPATCH_KIND,
    STATUS_KIND,
    TARGET_SCOPE,
    authorization_status_ref,
    dispatch_receipt_ref,
    target_fence_ref,
)
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationAuthorizationStatus,
    CoordinationRevokePayload,
)
from aigp_console_api.onboarding.executor import ExecutionContext, NonAccepted, OnboardingExecutor
from aigp_console_api.onboarding.service import header
from aigp_console_api.onboarding_contracts import (
    EffectRecord,
    ExecutionGrantRef,
    OnboardingJob,
    PlanStatus,
    TargetFence,
    TerminalNonAcceptanceObservation,
    TerminalNonAcceptanceRecord,
    canonical_bytes,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write
from aigp_console_api.providers.aws import coordination_nonacceptance_owner as module
from aigp_console_api.providers.aws import coordination_owner as original_owner_module
from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
    PAYLOAD_TYPE,
    PERMISSION_KIND,
    NativeNonAcceptanceAccounting,
    NativeNonAcceptanceOwner,
    NativeNonAcceptancePermission,
    NativeNonAcceptancePublicationPayload,
    NativeNonAcceptanceStatement,
)
from aigp_console_api.providers.aws.coordination_owner import (
    OWNER_EVIDENCE_KIND,
    OWNER_GRANT_USE_KIND,
    coordination_policy_digest,
    native_read_projection,
)


def signed(f, statement, *, key=None, payload_type=PAYLOAD_TYPE):
    payload = canonical_bytes(statement)
    signature = (key or f.kms.key).sign(dsse_pae(payload_type, payload), ec.ECDSA(hashes.SHA256()))
    return store(f.scenario.repository, SCOPE, {
        "payloadType": payload_type, "payload": base64.b64encode(payload).decode(),
        "signatures": [{"keyid": OWNER_KEY, "sig": base64.b64encode(signature).decode()}],
    }, schema="schema:coordination-nonacceptance-authority@v1")


def fixture(monkeypatch, *, rollover=False):
    monkeypatch.setattr(budget_tests, "NOW", datetime.now(UTC))
    make_reservation = budget_tests.reservation

    def canonical_reservation(*args, **kwargs):
        reservation = make_reservation(*args, **kwargs)
        return reservation.model_copy(update={"allocation": reservation.allocation.model_copy(
            update={"environment": "environment:production"})})

    # Derive ledger keys from the canonical identity before capturing baselines.
    monkeypatch.setattr(budget_tests, "reservation", canonical_reservation)
    initial, documents, after, _ = budget_tests.inputs(crossover=rollover)
    f = NativeOwnerFixture(counters=initial)
    s = f.scenario
    prior = s.service.read_set_resolver
    s.service.read_set_resolver = lambda binding, subject: (
        f.port.resolve_read_subject(binding, subject)
        if subject.subject_kind in {"approved-coordination-policy", OWNER_EVIDENCE_KIND}
        else prior(binding, subject))
    s.coordination.owner_port = f.port
    review = s.coordination.create_review(
        s.binding, s.user, "terminal-original-review", s.review_envelope(legacy_target_identity=GATEWAY))
    s.new_payload = s.artifact("terminal-original-payload", {"source_subject_ref": "source:retained-original"})
    plan = s.ready_plan(review)
    s.authorize(plan, review)
    operation, effect, grant = s.new_execution(plan)
    actions = s.coordination.dispatch_actions(s.binding, plan, operation, effect, grant, first_intent=True)
    s.repository.transaction(OnboardingExecutor._checked_actions(
        (*actions, Write(SCOPE, "effect", effect.ref, effect))))
    receipt = s.repository.get(SCOPE, DISPATCH_KIND, dispatch_receipt_ref(operation.ref, effect.ref),
                               type(next(v.value for v in actions if isinstance(v, Write))))
    effect = changed(effect, "worker:controlled", state="uncertain")
    operation = changed(operation, "worker:controlled", state="reconciliation_required")
    s.repository.replace(SCOPE, "effect", effect.ref, effect, effect.revision - 1)
    s.repository.replace(SCOPE, "operation", operation.ref, operation, operation.revision - 1)
    status = s.repository.get(SCOPE, "plan-status", "plan-status:" + plan.ref, PlanStatus)
    s.repository.replace(SCOPE, "plan-status", status.ref, changed(
        status, "worker:controlled", state="applying", operation_ref=operation.ref), status.revision)
    s.repository.insert(SCOPE, "job", operation.job_ref, OnboardingJob(
        **header(operation.job_ref, SCOPE, "worker:controlled"), operation_ref=operation.ref,
        state=operation.state))
    fence = TargetFence(
        **header(target_fence_ref(f.policy.acceptance_binding.identity), TARGET_SCOPE, "worker:controlled"),
        target_binding_ref=effect.target_binding_ref, epoch=1, operation_ref=operation.ref,
        effect_ref=effect.ref, unresolved=True)
    s.repository.insert(TARGET_SCOPE, "target", fence.ref, fence)
    observed = max(value.observed_at for value in receipt.counter_baselines)
    now = observed + timedelta(seconds=3)
    for reservation in documents[0]["budget_reservations"]:
        reservation["created_at"] = (observed + timedelta(milliseconds=100)).isoformat()
    for projection in after.values():
        projection["updated_at"] = {"S": (observed + timedelta(seconds=1)).isoformat()}
    for pin in f.port._counter_pins(f.policy):
        f.native.item_views[(pin.resource_arn, tuple(sorted(pin.item_key.items())))] = {"Item": after[pin.ref]}
    accounting = {key: value for key, value in documents[0].items() if key != "ordinary_traffic_verified"}
    accounting.update(schema_version="aigp.native-settlement-nonacceptance.v1", native_outcome="succeeded")
    observation = TerminalNonAcceptanceObservation(
        schema_version="aigp.acceptance-terminal-nonacceptance.v1", disposition="acceptance_not_established",
        native_outcome="succeeded", accounting_status="settled",
        scope_ref=SCOPE, operation_ref=operation.ref, effect_ref=effect.ref,
        plan_ref=plan.ref, plan_digest=plan.plan_digest, command_digest=operation.command_digest,
        snapshot_ref=s.old_snapshot.ref, snapshot_digest=s.old_snapshot.snapshot_digest,
        source_subject_ref="source:retained-original", source_revision=s.old_snapshot.source_revision,
        sdk_release_ref=s.old_snapshot.sdk_release_ref,
        snapshot_configuration_digest=s.old_snapshot.configuration_digest,
        recovery_reader_digest=content_digest("original-reviewed-reader"),
        recovery_configuration_digest=content_digest({"original": "configuration"}),
        target_binding_ref=effect.target_binding_ref, target_epoch=effect.target_epoch,
        desired_postcondition_digest=effect.desired_postcondition_digest, owner=effect.owner,
        adapter_ref=effect.adapter_ref, adapter_version=effect.adapter_version,
        native_operation_ref=accounting["request_ref"], captured_response_digest=content_digest({}),
        reason_code="acceptance_delivery_unverifiable", source="controlled-retained-source",
        observed_at=now, expires_at=now + timedelta(seconds=120), dispatch_quiescent=True,
        accounting_obligations_resolved=True, pending_delivery_obligations_preserved=True)
    statement = NativeNonAcceptanceStatement(
        schema_version="aigp.coordination-nonacceptance-statement.v1", action="resolve-nonacceptance",
        policy_digest=coordination_policy_digest(f.policy), owner_ref=f.policy.owner_ref,
        owner_grant_ref="owner-grant:fresh-terminal-resolution", not_before=now,
        expires_at=now + timedelta(minutes=3), observation=observation,
        accounting=NativeNonAcceptanceAccounting.model_validate(accounting),
        dispatch_receipt_digest=receipt.receipt_digest,
        historical_owner_statement_digest=content_digest(f.statement),
        legacy_snapshot_digest=f.legacy.digest, current_source_digest=f.source_digest,
        current_configuration_digest=content_digest(f.approved),
        current_owner_publication_revision=f.evidence.revision,
        current_owner_publication_digest=content_digest(f.evidence),
        read_pins_digest=content_digest(f.policy.read_pins),
        native_read_digests={pin.ref: content_digest(native_read_projection(pin, f.native.result_for(pin)))
                             for pin in f.policy.read_pins},
        maintenance_verification_ref=f.release.ref,
        maintenance_invariant_digest=f.maintenance_manifest.invariant_digest,
        participating_writer_inventory_digest=f.hold.permit.inventory_digest)
    class Clock:
        @staticmethod
        def now(_):
            return now
    monkeypatch.setattr(module, "datetime", Clock)
    # The historical owner remains authenticated at receipt.created_at; do not
    # give its old permission this current resolution clock or extend expiry.
    monkeypatch.setattr(original_owner_module, "datetime", Clock)
    return f, statement, operation, effect, plan, grant, fence


def publish(f, statement, *, key=None):
    artifact = signed(f, statement, key=key)
    permission = f.port.publish_nonacceptance(f.scenario.binding, f.scenario.user, artifact.digest,
        envelope(NativeNonAcceptancePublicationPayload,
                 {"policy_ref": f.policy.policy_ref, "evidence_artifact": artifact}))
    return permission, artifact


def proof(f, statement, artifact):
    evidence = {"resolution_authority": artifact.model_dump(mode="json"),
                "accounting": statement.accounting.model_dump(mode="json"),
                "captured_response": {"digest": content_digest({}), "business_verified": False}}
    evidence_artifact = store(f.scenario.repository, SCOPE,
        {"observation": statement.observation.model_dump(mode="json"), "evidence": evidence},
        schema="schema:terminal-nonacceptance-evidence@v1")
    return TerminalNonAcceptanceRecord(
        **header("terminal-proof:controlled", SCOPE, "service:controlled-retained-reader"),
        observation=statement.observation, evidence_artifact=evidence_artifact)


def test_real_signed_owner_permission_drives_check_only_core_resolution_without_acceptance(monkeypatch):
    f, statement, operation, effect, plan, grant, fence = fixture(monkeypatch)
    s = f.scenario
    assert s.binding.environment == "environment:production"
    for reservation in statement.accounting.budget_reservations:
        assert isinstance(reservation, CostReservation)
        assert reservation.allocation.environment == s.binding.environment
        assert CostReservation.model_validate(
            reservation.model_dump(mode="json")).allocation.environment == s.binding.environment
    permission, artifact = publish(f, statement)
    record = proof(f, statement, artifact)
    checks = s.coordination.nonacceptance_checks(s.binding, plan, operation, effect, grant, record)
    assert all(isinstance(value, Check) for value in checks)
    assert any(value.kind == PERMISSION_KIND for value in checks)
    assert any(value.kind == OWNER_GRANT_USE_KIND for value in checks)
    s.service.authority = SimpleNamespace(authorize=lambda *_args, **_kwargs: None)
    registration = SimpleNamespace(adapter=SimpleNamespace(read_back_nonacceptance=lambda _: record),
                                   coordination_guard=s.coordination)
    context = ExecutionContext(s.binding, plan, operation, effect, grant,
                               SimpleNamespace(data={"source_subject_ref": "source:retained-original"}))
    # Match the trusted controlled clock so no future proof is accepted.
    from aigp_console_api.onboarding import executor as executor_module
    monkeypatch.setattr(executor_module, "datetime", module.datetime)
    result = OnboardingExecutor(s.service)._observe_nonacceptance(
        context, registration, NonAccepted("acceptance_delivery_unverifiable"), fence.ref)
    assert result.state == "failed" and result.failure_code == "acceptance_delivery_unverifiable"
    current = s.repository.get(SCOPE, "effect", effect.ref, EffectRecord)
    assert current.terminal_disposition == "acceptance_not_established"
    assert current.postcondition_digest is None and current.verification_refs == ()
    assert not s.repository.get(TARGET_SCOPE, "target", fence.ref, TargetFence).unresolved
    assert s.repository.get(SCOPE, PERMISSION_KIND, permission.ref, NativeNonAcceptancePermission) == permission
    assert_original_unchanged(s)


@pytest.mark.parametrize("field,value", [
    ("environment", "production"),
    ("environment", "environment:validation"),
    ("environment", "environment:environment:production"),
    ("application", "application:foreign"),
])
def test_signed_settlement_requires_exact_application_and_full_environment_identity(
        monkeypatch, field, value):
    f, statement, _, effect, _, _, fence = fixture(monkeypatch)
    accounting = statement.accounting.model_dump(mode="json")
    # One correctly scoped reservation cannot hide a foreign second component.
    accounting["budget_reservations"][-1]["allocation"][field] = value
    typed = NativeNonAcceptanceAccounting.model_validate(accounting)
    assert getattr(typed.budget_reservations[-1].allocation, field) == value
    statement = statement.model_copy(update={"accounting": typed})
    artifact = signed(f, statement)
    with pytest.raises(ValueError, match="settlement belongs to another application/environment"):
        NativeNonAcceptanceOwner(f.port).checked(
            f.scenario.binding, f.policy, artifact, principal=f.scenario.user)
    with pytest.raises(HTTPException):
        publish(f, statement)
    s = f.scenario
    assert not s.repository.list(SCOPE, PERMISSION_KIND, NativeNonAcceptancePermission)
    assert s.repository.get(SCOPE, "effect", effect.ref, EffectRecord) == effect
    assert s.repository.get(TARGET_SCOPE, "target", fence.ref, TargetFence) == fence
    assert_original_unchanged(s)


def test_native_bridge_uses_normal_published_original_evidence_without_any_factory_hooks(monkeypatch):
    from aigp_console_api.providers.aws.application_onboarding import NativeEffectBridge
    f, statement, operation, effect, plan, grant, _ = fixture(monkeypatch)
    permission, _ = publish(f, statement)
    f.composition.coordination_owner = f.port
    f.composition.retained_recovery_readers = ()
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Recovery must not run a current factory or reinterpret original SDK04")
    f.entry["descriptors"] = {f.policy.effect_kind: {
        name: forbidden for name in ("start", "poll", "reconcile", "read_back")}}
    bridge = NativeEffectBridge(f.composition, f.policy.effect_kind)
    context = ExecutionContext(
        f.scenario.binding, plan, operation, effect, grant,
        SimpleNamespace(data={"source_subject_ref": statement.observation.source_subject_ref}))
    assert bridge.reconcile(context) == NonAccepted("acceptance_delivery_unverifiable")
    record = bridge.read_back_nonacceptance(context)
    assert record.observation == statement.observation
    assert record.observation.sdk_release_ref == f.scenario.old_snapshot.sdk_release_ref
    assert record.observation.expires_at == statement.observation.expires_at
    assert f.scenario.coordination.nonacceptance_checks(
        f.scenario.binding, plan, operation, effect, grant, record)
    assert f.scenario.repository.get(
        SCOPE, PERMISSION_KIND, permission.ref, NativeNonAcceptancePermission) == permission


def test_human_resolution_denies_protected_scope_before_original_or_native_reads(monkeypatch):
    f, statement, *_ = fixture(monkeypatch)
    artifact = signed(f, statement)
    original_record = f.scenario.coordination._record
    loaded = []
    protected_scope = "scope:another-preserved-application"
    metadata = {
        "coordination-maintenance-release": SimpleNamespace(hold_ref="hold:protected"),
        "coordination-maintenance-hold": SimpleNamespace(
            review_kind="coordination-maintenance-review", review_ref="review:protected"),
        "coordination-maintenance-review": SimpleNamespace(
            legacy=SimpleNamespace(legacy_scope_ref=SCOPE),
            owner_evidence=SimpleNamespace(protected_participants=(
                SimpleNamespace(legacy=SimpleNamespace(legacy_scope_ref=protected_scope)),))),
    }

    def records(scope, kind, ref, model):
        loaded.append((scope, kind))
        if kind in metadata:
            assert scope == SCOPE
            return metadata[kind]
        return original_record(scope, kind, ref, model)

    def require(action, scope):
        assert action == "onboarding:read"
        if scope == protected_scope:
            raise PermissionError("controlled missing protected read authority")

    monkeypatch.setattr(f.scenario.coordination, "_record", records)
    monkeypatch.setattr(f.port, "_read", lambda *_args, **_kwargs: pytest.fail("No native projection may be read"))
    monkeypatch.setattr(f.port, "_counter_projection", lambda *_: pytest.fail("No native counter may be read"))
    with pytest.raises(PermissionError):
        NativeNonAcceptanceOwner(f.port).checked(
            f.scenario.binding, f.policy, artifact, principal=SimpleNamespace(require=require))
    assert loaded == [
        (SCOPE, "coordination-maintenance-release"),
        (SCOPE, "coordination-maintenance-hold"),
        (SCOPE, "coordination-maintenance-review"),
    ]


def test_owner_final_cas_includes_exported_protected_preservation_checks(monkeypatch):
    from aigp_console_api.onboarding.coordination_maintenance import CoordinationMaintenanceService
    f = NativeOwnerFixture()
    release, infrastructure = f.port._verify_maintenance(
        f.scenario.binding, f.entry, f.policy, f.statement, f.composition.manifest(f.scenario.binding, f.entry))
    protected = Check("scope:protected", "operation", "operation:protected", 3)
    prior = f.scenario.coordination._preservation_checks
    calls = []

    def preservation(service, binding, review):
        calls.append(review.ref)
        return (*prior(binding, review), protected)

    monkeypatch.setattr(CoordinationMaintenanceService, "preservation_checks", preservation, raising=False)
    checks = f.port._maintenance_checks(f.scenario.binding, release, infrastructure)
    assert protected in checks and len(calls) == 1


def test_missing_published_permission_cannot_generate_or_sign_authority(monkeypatch):
    f, _, operation, effect, plan, grant, _ = fixture(monkeypatch)
    context = ExecutionContext(f.scenario.binding, plan, operation, effect, grant, None)
    owner = NativeNonAcceptanceOwner(f.port)
    assert owner.selected(context) is None and owner.read_back(context) is None
    assert not f.scenario.repository.list(SCOPE, PERMISSION_KIND, NativeNonAcceptancePermission)


@pytest.mark.parametrize("field,value", [
    ("owner_grant_ref", "owner-grant:acceptance"),
    ("owner_grant_ref", "owner-grant:controlled-release"),
    ("dispatch_receipt_digest", "sha256:" + "0" * 64),
    ("historical_owner_statement_digest", "sha256:" + "0" * 64),
    ("legacy_snapshot_digest", "sha256:" + "0" * 64),
    ("current_source_digest", "sha256:" + "0" * 64),
    ("current_configuration_digest", "sha256:" + "0" * 64),
    ("current_owner_publication_revision", 2),
])
def test_even_trusted_signed_foreign_stale_or_reused_permission_cannot_publish(monkeypatch, field, value):
    f, statement, *_ = fixture(monkeypatch)
    with pytest.raises(HTTPException):
        publish(f, statement.model_copy(update={field: value}))
    assert not f.scenario.repository.list(SCOPE, PERMISSION_KIND, NativeNonAcceptancePermission)
    assert_original_unchanged(f.scenario)


def test_separate_signature_namespace_and_current_key_are_required(monkeypatch):
    f, statement, *_ = fixture(monkeypatch)
    foreign = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(HTTPException):
        publish(f, statement, key=foreign)
    f.kms.enabled = False
    with pytest.raises(HTTPException):
        publish(f, statement)
    f.kms.enabled = True
    descriptor = signed(f, statement, payload_type="application/vnd.aigp.coordination-owner+json")
    with pytest.raises(HTTPException):
        f.port.publish_nonacceptance(f.scenario.binding, f.scenario.user, "wrong-domain",
            envelope(NativeNonAcceptancePublicationPayload,
                     {"policy_ref": f.policy.policy_ref, "evidence_artifact": descriptor}))


@pytest.mark.parametrize("failure", ["immutable-liability", "counter-drift", "source", "receipt", "scope", "foreign-proof"])
def test_current_native_and_sealed_original_bindings_are_required_at_recovery(monkeypatch, failure):
    f, statement, operation, effect, plan, grant, _ = fixture(monkeypatch)
    permission, artifact = publish(f, statement)
    record = proof(f, statement, artifact)
    if failure == "immutable-liability":
        f.native.views[next(pin.resource_arn for pin in f.policy.read_pins
                            if pin.kind == "dynamodb-item" and pin.ref not in {
                                p.ref for p in f.port._counter_pins(f.policy)})]["Item"]["amount"] = {"N": "0.160006"}
    elif failure == "counter-drift":
        pin = f.port._counter_pins(f.policy)[0]
        f.native.item_views[(pin.resource_arn, tuple(sorted(pin.item_key.items())))]["Item"]["spent"] = {"N": "0.5"}
    elif failure == "source":
        record = record.model_copy(update={"observation": record.observation.model_copy(
            update={"source_revision": "foreign"})})
    elif failure == "receipt":
        receipt = f.scenario.repository.get(
            SCOPE, DISPATCH_KIND, dispatch_receipt_ref(operation.ref, effect.ref),
            __import__("aigp_console_api.onboarding.coordination_contracts", fromlist=["CoordinationDispatchReceipt"]).CoordinationDispatchReceipt)
        f.scenario.repository.replace(SCOPE, DISPATCH_KIND, receipt.ref,
            changed(receipt, "concurrent", configuration_digest=content_digest("foreign")), receipt.revision)
    elif failure == "scope":
        record = record.model_copy(update={"scope_ref": "scope:foreign"})
    else:
        wrong = signed(f, statement.model_copy(update={"owner_grant_ref": "owner-grant:other"}))
        record = proof(f, statement, wrong)
    with pytest.raises((ValueError, HTTPException)):
        f.scenario.coordination.nonacceptance_checks(f.scenario.binding, plan, operation, effect, grant, record)
    assert f.scenario.repository.get(SCOPE, PERMISSION_KIND, permission.ref, NativeNonAcceptancePermission) == permission


def test_revocation_and_expired_acceptance_are_separate_from_current_resolution_permission(monkeypatch):
    f, statement, operation, effect, plan, grant, _ = fixture(monkeypatch)
    permission, artifact = publish(f, statement)
    record = proof(f, statement, artifact)
    s = f.scenario
    auth_status = s.repository.get(SCOPE, STATUS_KIND, authorization_status_ref(
        s.coordination.authorization_for_plan(s.binding, plan)[0].ref), CoordinationAuthorizationStatus)
    s.repository.replace(SCOPE, STATUS_KIND, auth_status.ref,
                         changed(auth_status, "owner:controlled", state="revoked"), auth_status.revision)
    expired = changed(grant, "owner:controlled", revocation_status="revoked",
                      expires_at=statement.not_before - timedelta(seconds=1))
    s.repository.replace(SCOPE, "grant", grant.ref, expired, grant.revision)
    assert s.coordination.nonacceptance_checks(s.binding, plan, operation, effect, expired, record)
    revoked = f.port.revoke_nonacceptance(s.binding, s.user, permission.ref, "revoke-resolution",
        envelope(CoordinationRevokePayload, {"reason_code": "owner_revoked"},
                 subject=permission.ref, revision=permission.revision))
    assert revoked.state == "revoked"
    with pytest.raises(ValueError):
        s.coordination.nonacceptance_checks(s.binding, plan, operation, effect, expired, record)
    assert s.repository.get(SCOPE, "grant", grant.ref, ExecutionGrantRef) == expired


@pytest.mark.parametrize("kind", ["binding", "plan", "operation", "effect", "grant"])
def test_owner_port_rejects_stale_or_foreign_passed_context_before_native_read(monkeypatch, kind):
    f, statement, operation, effect, plan, grant, _ = fixture(monkeypatch)
    _, artifact = publish(f, statement)
    record = proof(f, statement, artifact)
    context = dict(binding=f.scenario.binding, plan=plan, operation=operation, effect=effect, grant=grant)
    context[kind] = changed(context[kind], "actor:stale")
    before = len(f.native.calls)
    with pytest.raises((ValueError, HTTPException)):
        f.port.nonacceptance_checks(
            context["binding"], context["plan"], context["operation"], context["effect"], context["grant"], record)
    assert len(f.native.calls) == before


def test_signed_financial_rollover_keeps_unconsumed_old_day_and_uses_actual_reservation_windows(monkeypatch):
    f, statement, *_ = fixture(monkeypatch, rollover=True)
    permission, _ = publish(f, statement)
    assert permission.state == "current"
    assert any(window.key == "day:2026-10-26" for reservation in statement.accounting.budget_reservations
               for window in reservation.windows)
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("kind", [PERMISSION_KIND, OWNER_GRANT_USE_KIND, OWNER_EVIDENCE_KIND, DISPATCH_KIND])
def test_all_current_resolution_fences_are_atomic_with_final_disposition(monkeypatch, kind):
    f, statement, operation, effect, plan, grant, fence = fixture(monkeypatch)
    permission, artifact = publish(f, statement)
    record = proof(f, statement, artifact)
    checks = f.scenario.coordination.nonacceptance_checks(
        f.scenario.binding, plan, operation, effect, grant, record)
    selected = next(value for value in checks if value.kind == kind)
    repository = f.scenario.repository
    raw = __import__("json").loads(repository.records[(selected.scope_ref, selected.kind, selected.ref)])
    raw["revision"] += 1
    repository.records[(selected.scope_ref, selected.kind, selected.ref)] = canonical_bytes(raw)
    with pytest.raises(HTTPException):
        repository.transaction((*checks, Write(SCOPE, "terminal-nonacceptance", record.ref, record)))
    assert not repository.list(SCOPE, "terminal-nonacceptance", TerminalNonAcceptanceRecord)
    assert repository.get(TARGET_SCOPE, "target", fence.ref, TargetFence).unresolved
