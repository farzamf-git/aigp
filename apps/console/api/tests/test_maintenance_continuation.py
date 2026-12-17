"""Signed guarded continuation over controlled native transcripts; no AWS calls."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_maintenance_routes import HttpFixture, expiring
from apps.console.api.tests.test_native_coordination_owner import TABLE
from apps.console.api.tests.test_native_maintenance_owner import NativeMaintenanceFixture
from apps.console.api.tests.test_native_protected_maintenance import configure_protected
from apps.console.api.tests.test_onboarding_coordination import (
    SCOPE,
    assert_original_unchanged,
    envelope,
    principal,
)
from aigp_console_api.onboarding import maintenance_routes as routes
from aigp_console_api.onboarding.coordination import TARGET_SCOPE
from aigp_console_api.onboarding.coordination_maintenance import (
    CONTINUATION_KIND,
    HOLD_KIND,
    STATUS_KIND,
    MaintenanceContinuation,
    MaintenanceContinuationVerification,
    MaintenanceHold,
    MaintenanceHoldStatus,
)
from aigp_console_api.onboarding_contracts import (
    CommandResult,
    TargetFence,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Write
from aigp_console_api.providers.aws import coordination_maintenance_owner as native_owner
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.coordination_maintenance_owner import (
    ApprovedMaintenanceContinuationPolicy,
)


def held_records(f):
    repository = f.scenario.repository
    return (
        repository.get(SCOPE, STATUS_KIND, f.maintenance._status_ref(f.hold.ref),
                       MaintenanceHoldStatus),
        repository.get(TARGET_SCOPE, "target", f.hold.infrastructure_fence_ref, TargetFence),
    )


def enable_continuation(f, *, partial=True):
    """Controlled deployment opt-in; original policy and held manifest unchanged."""
    f.continuation_policy = ApprovedMaintenanceContinuationPolicy(
        policy_ref="maintenance-continuation-policy:exact-held-manifest",
        maintenance_policy_ref=f.policy.policy_ref,
        maintenance_policy_digest=content_digest(f.policy),
        hold_ref=f.hold.ref, hold_digest=f.hold.hold_digest,
        manifest_digest=content_digest(f.hold.manifest),
    )
    configuration = deepcopy(f.approved.configuration)
    if partial:
        configuration["maintenance_stage"] = "partial-not-final"
    f.entry["approved"] = ApprovedApplicationAdapter.model_validate({
        **f.approved.model_dump(mode="json"),
        "maintenance_continuation_policies": [f.continuation_policy.model_dump(mode="json")],
        "configuration": configuration, "configuration_digest": content_digest(configuration),
    })
    f.port.continuation_policy_ref = f.continuation_policy.policy_ref


def prepare_continuation(f, *, now=None, changes=None, digests=None):
    status, fence = held_records(f)
    now = now or datetime.now(UTC)
    values = dict(
        scope_ref=SCOPE, continuation_policy_ref=f.continuation_policy.policy_ref,
        continuation_policy_digest=content_digest(f.continuation_policy),
        hold_ref=f.hold.ref, hold_digest=f.hold.hold_digest,
        review_ref=f.hold.review_ref, review_digest=f.hold.review_digest,
        hold_status_revision=status.revision, hold_status_digest=content_digest(status),
        infrastructure_fence_ref=f.hold.infrastructure_fence_ref,
        infrastructure_fence_revision=fence.revision, infrastructure_fence_digest=content_digest(fence),
        target_epoch=f.hold.target_epoch, manifest_digest=content_digest(f.hold.manifest),
        legacy_snapshot_digest=f.review.legacy.digest,
        infrastructure_binding=f.policy.infrastructure_binding,
        owner_ref=f.policy.owner_ref, owner_grant_ref="owner-grant:distinct-current-continuation",
        participating_bindings=f.hold.permit.participating_bindings,
        participant_fences=f.hold.participant_fences,
        protected_participants=f.hold.permit.protected_participants,
        inventory_digest=f.hold.permit.inventory_digest,
        invariant_digest=f.hold.manifest.invariant_digest,
        before_configuration_digest=f.hold.manifest.before_configuration_digest,
        expected_configuration_digest=f.hold.manifest.expected_configuration_digest,
        expected_source_digest=f.hold.manifest.expected_source_digest,
        source_digest=f.source_digest, configuration_digest=content_digest(f.entry["approved"]),
        inventory_complete=True, provider_readback_verified=True, owner_authority_current=True,
        old_dispatch_excluded=True, participating_writers_excluded=True,
        legacy_records_preserved=True, financial_obligations_preserved=True,
        evidence_artifact=f.scenario.owner_artifact, read_set=f.classification.read_set,
        observed_at=now, expires_at=now + timedelta(seconds=290),
        not_before=now, permission_expires_at=now + timedelta(seconds=890),
    )
    values.update(changes or {})
    f.continuation_proof = MaintenanceContinuationVerification(**values)
    f.port.continuation_artifact = f.packet("continuation", f.continuation_proof, digests=digests)
    return f.continuation_proof


def continued_fixture():
    f = NativeMaintenanceFixture()
    f.acquire()
    enable_continuation(f)
    prepare_continuation(f)
    return f


def continue_command(f):
    return envelope(routes.MaintenanceContinuationPayload, {
        "policy_ref": f.policy.policy_ref,
        "continuation_policy_ref": f.continuation_policy.policy_ref,
        "hold_ref": f.hold.ref, "continuation_artifact": f.port.continuation_artifact,
    }, subject=f.hold.ref, revision=f.hold.revision)


def test_expired_original_permission_gets_distinct_append_only_authority_for_actual_partial_state(
    monkeypatch,
):
    f = NativeMaintenanceFixture()
    f.acquire()
    enable_continuation(f)
    now = f.hold.permit.expires_at + timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(native_owner, "datetime", Clock)
    f.maintenance.clock = lambda: now
    prepare_continuation(f, now=now)
    before = deepcopy(f.scenario.repository.records)
    result = f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert result.verification.configuration_digest != f.hold.manifest.expected_configuration_digest
    assert result.verification.configuration_digest != f.hold.manifest.before_configuration_digest
    assert result.verification.expected_configuration_digest == f.hold.manifest.expected_configuration_digest
    assert result.verification.not_before > f.hold.permit.expires_at
    assert result.continuation_digest == content_digest(result.content())
    assert f.scenario.repository.get(SCOPE, CONTINUATION_KIND, result.ref, MaintenanceContinuation) == result
    assert len(f.scenario.repository.records) == len(before) + 1
    assert all(f.scenario.repository.records[key] == value for key, value in before.items())
    assert held_records(f)[0].state == "held"
    assert held_records(f)[1].unresolved is True
    assert f.scenario.repository.get(SCOPE, HOLD_KIND, f.hold.ref, MaintenanceHold) == f.hold
    assert_original_unchanged(f.scenario)
    with pytest.raises(HTTPException):
        f.maintenance.acquire(f.scenario.binding, f.review.ref, f.hold.manifest,
                              review_kind=f.hold.review_kind)
    f.port.release_artifact = f.port.continuation_artifact
    with pytest.raises(HTTPException):
        f.maintenance.release(f.scenario.binding, f.hold.ref)


@pytest.mark.parametrize("field,value", [
    ("hold_ref", "hold:foreign"), ("hold_digest", "sha256:" + "a" * 64),
    ("review_ref", "review:foreign"), ("review_digest", "sha256:" + "a" * 64),
    ("hold_status_revision", 2), ("hold_status_digest", "sha256:" + "a" * 64),
    ("infrastructure_fence_ref", "target:foreign"), ("infrastructure_fence_revision", 2),
    ("infrastructure_fence_digest", "sha256:" + "a" * 64), ("target_epoch", 2),
    ("manifest_digest", "sha256:" + "a" * 64), ("legacy_snapshot_digest", "sha256:" + "a" * 64),
    ("invariant_digest", "sha256:" + "a" * 64),
    ("before_configuration_digest", "sha256:" + "a" * 64),
    ("expected_configuration_digest", "sha256:" + "a" * 64),
    ("expected_source_digest", "sha256:" + "a" * 64),
    ("continuation_policy_ref", "policy:foreign"),
    ("continuation_policy_digest", "sha256:" + "a" * 64),
    ("scope_ref", "scope:foreign"), ("owner_ref", "owner:foreign"),
    ("source_digest", "sha256:" + "a" * 64), ("configuration_digest", "sha256:" + "a" * 64),
])
def test_real_signed_changed_hold_scope_or_current_state_never_appends(field, value):
    f = continued_fixture()
    prepare_continuation(f, changes={field: value})
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("field", [
    "inventory_complete", "provider_readback_verified", "owner_authority_current",
    "old_dispatch_excluded", "participating_writers_excluded",
    "legacy_records_preserved", "financial_obligations_preserved",
])
def test_real_signed_ineligible_preservation_or_authority_never_appends(field):
    f = continued_fixture()
    prepare_continuation(f, changes={field: False})
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


def test_changed_ordered_inventory_cannot_replace_original_held_participants():
    f = continued_fixture()
    participants = tuple(reversed(f.hold.permit.participating_bindings))
    prepare_continuation(f, changes={
        "participating_bindings": participants, "inventory_digest": content_digest(participants),
    })
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["missing", "other-hold", "other-manifest", "other-parent"])
def test_additional_installed_opt_in_is_exact_and_not_created_by_signed_owner_packet(change):
    f = continued_fixture()
    values = f.continuation_policy.model_dump(mode="json")
    if change == "missing":
        approved = {**f.entry["approved"].model_dump(mode="json"), "maintenance_continuation_policies": []}
    else:
        field = {"other-hold": "hold_digest", "other-manifest": "manifest_digest",
                 "other-parent": "maintenance_policy_digest"}[change]
        values[field] = "sha256:" + "a" * 64
        approved = {**f.entry["approved"].model_dump(mode="json"),
                    "maintenance_continuation_policies": [values]}
    before = deepcopy(f.scenario.repository.records)
    if change == "other-parent":
        with pytest.raises(ValidationError):
            ApprovedApplicationAdapter.model_validate(approved)
    else:
        f.entry["approved"] = ApprovedApplicationAdapter.model_validate(approved)
        with pytest.raises(HTTPException):
            f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["expired-proof", "future-proof", "expired-permission",
                                    "future-permission", "long-proof", "long-permission"])
def test_continuation_has_closed_current_five_minute_proof_and_fifteen_minute_permission(change):
    f = continued_fixture()
    now = datetime.now(UTC)
    changes = {
        "expired-proof": {"observed_at": now - timedelta(minutes=2),
                          "expires_at": now - timedelta(seconds=1)},
        "future-proof": {"observed_at": now + timedelta(seconds=10),
                         "expires_at": now + timedelta(seconds=50)},
        "expired-permission": {"not_before": now - timedelta(minutes=2),
                               "permission_expires_at": now - timedelta(seconds=1)},
        "future-permission": {"not_before": now + timedelta(seconds=10),
                              "permission_expires_at": now + timedelta(seconds=50)},
        "long-proof": {"expires_at": now + timedelta(seconds=301)},
        "long-permission": {"permission_expires_at": now + timedelta(seconds=901)},
    }[change]
    before = deepcopy(f.scenario.repository.records)
    if change.startswith("long-"):
        with pytest.raises(ValidationError):
            prepare_continuation(f, now=now, changes=changes)
    else:
        prepare_continuation(f, now=now, changes=changes)
        with pytest.raises(HTTPException):
            f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("changed_subject", ["status", "fence", "legacy"])
def test_conditional_transaction_rejects_change_after_owner_reads(changed_subject):
    f = continued_fixture()
    original = f.port.continue_hold

    def concurrent_change(*args):
        proof = original(*args)
        status, fence = held_records(f)
        if changed_subject == "legacy":
            item = f.scenario.old_effect
            scope, kind = item.scope_ref, "effect"
            replacement = changed(item, "owner:concurrent", state="waiting_provider")
        elif changed_subject == "status":
            item, scope, kind = status, SCOPE, STATUS_KIND
            replacement = changed(item, "owner:concurrent")
        else:
            item, scope, kind = fence, TARGET_SCOPE, "target"
            replacement = changed(item, "owner:concurrent")
        f.scenario.repository.transaction((Write(scope, kind, item.ref, replacement, item.revision),))
        return proof

    f.port.continue_hold = concurrent_change
    with pytest.raises(HTTPException) as error:
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert error.value.status_code == 409
    assert not f.scenario.repository.list(SCOPE, CONTINUATION_KIND, MaintenanceContinuation)


def test_expiry_during_final_preservation_checks_prevents_append():
    f = continued_fixture()
    now = datetime.now(UTC)
    f.maintenance.clock = lambda: now
    prepare_continuation(f, now=now, changes={"permission_expires_at": now + timedelta(seconds=1)})
    original = f.scenario.coordination._preservation_checks

    def advance_clock(*args):
        nonlocal now
        result = original(*args)
        now += timedelta(seconds=2)
        return result

    f.scenario.coordination._preservation_checks = advance_clock
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


def test_normal_http_continuation_is_idempotent_without_replacing_original_hold_or_dispatch(monkeypatch):
    h = HttpFixture(monkeypatch)
    h.acquire()
    f = h.native
    enable_continuation(f)
    prepare_continuation(f)
    command = continue_command(f)
    before = deepcopy(f.scenario.repository.records)
    response = h.post("/continuations", command, "actual-continuation")
    assert response.status_code == 201, response.text
    actual = MaintenanceContinuation.model_validate(response.json())
    assert actual.continuation_digest == content_digest(actual.content())
    assert h.post("/continuations", command, "actual-continuation").json() == response.json()
    assert len(f.scenario.repository.records) == len(before) + 2
    assert all(f.scenario.repository.records[key] == value for key, value in before.items())
    assert len(f.scenario.repository.list(SCOPE, CONTINUATION_KIND, MaintenanceContinuation)) == 1
    command_results = f.scenario.repository.list(SCOPE, "command", CommandResult)
    assert sum(result.result_kind == CONTINUATION_KIND for result in command_results) == 1
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("role", ["observer", "builder", "wildcard", "expired"])
def test_normal_http_continuation_requires_fresh_finite_current_owner(role, monkeypatch):
    h = HttpFixture(monkeypatch)
    h.acquire()
    enable_continuation(h.native)
    prepare_continuation(h.native)
    users = {
        "observer": expiring(principal(("onboarding:read",))),
        "builder": expiring(principal(("onboarding:read", "onboarding:plan", "onboarding:apply"))),
        "wildcard": expiring(principal(("*",))),
        "expired": expiring(h.owner, expired=True),
    }
    h.request_user = h.current_user = users[role]
    before = deepcopy(h.native.scenario.repository.records)
    response = h.post("/continuations", continue_command(h.native), "forbidden-continuation")
    assert response.status_code == 403, response.text
    assert h.native.scenario.repository.records == before


def test_historical_adapter_wire_omits_unselected_continuation_approval():
    f = NativeMaintenanceFixture()
    values = f.approved.model_dump(mode="json")
    assert "maintenance_continuation_policies" not in values
    assert ApprovedApplicationAdapter.model_validate(values).model_dump(mode="json") == values


def test_real_signature_over_changed_financial_readback_cannot_authorize_continuation():
    f = continued_fixture()
    f.native.views[TABLE]["Item"]["amount"] = {"N": "0"}
    prepare_continuation(f)  # Fresh actual signature over the changed native projection.
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["revoked-owner", "removed-opt-in", "changed-read-set"])
def test_current_authority_and_original_read_preconditions_remain_required(change):
    f = continued_fixture()
    if change == "revoked-owner":
        f.native.after_read = lambda _: setattr(f, "actor_current", False)
    elif change == "removed-opt-in":
        f.native.after_read = lambda _: f.entry.update(approved=f.approved)
    else:
        subjects = tuple(value.model_copy(update={"logical_revision": 2})
                         for value in f.continuation_proof.read_set)
        prepare_continuation(f, changes={"read_set": subjects})
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before


@pytest.mark.parametrize("change", ["unchanged", "omitted-protected", "changed-protected-record"])
def test_protected_unresolved_intent_is_preserved_without_dispatch_or_record_changes(change):
    f = NativeMaintenanceFixture()
    protected = configure_protected(f)
    f.acquire()
    enable_continuation(f)
    prepare_continuation(f)
    if change == "omitted-protected":
        prepare_continuation(f, changes={"protected_participants": ()})
    elif change == "changed-protected-record":
        record = f.scenario.repository.get(
            protected.legacy.legacy_scope_ref, "effect", protected.legacy.effect_ref,
            type(f.scenario.old_effect))
        f.scenario.repository.transaction((Write(
            record.scope_ref, "effect", record.ref,
            changed(record, "owner:concurrent", state="waiting_provider"), record.revision),))
    before = deepcopy(f.scenario.repository.records)
    if change == "unchanged":
        result = f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
        assert result.verification.protected_participants == (protected,)
        assert len(f.scenario.repository.records) == len(before) + 1
    else:
        with pytest.raises(HTTPException):
            f.maintenance.continue_hold(f.scenario.binding, f.hold.ref)
        assert len(f.scenario.repository.records) == len(before)
    assert all(f.scenario.repository.records[key] == value for key, value in before.items())
    protected_fence = f.scenario.repository.get(
        TARGET_SCOPE, "target", protected.legacy.legacy_fence_ref, TargetFence)
    assert protected_fence.unresolved is True
    assert protected_fence.operation_ref == protected.legacy.operation_ref


def test_http_replay_after_permission_expiry_remains_historical_and_does_not_renew(monkeypatch):
    h = HttpFixture(monkeypatch)
    h.acquire()
    f = h.native
    enable_continuation(f)
    prepare_continuation(f)
    command = continue_command(f)
    response = h.post("/continuations", command, "historical-continuation")
    assert response.status_code == 201, response.text
    actual = MaintenanceContinuation.model_validate(response.json())
    now = actual.verification.permission_expires_at + timedelta(seconds=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(routes, "datetime", Clock)
    h.request_user = h.current_user = replace(
        h.owner, identity=h.owner.identity.model_copy(update={
            "expires_at": now + timedelta(minutes=5),
        }))
    before = deepcopy(f.scenario.repository.records)
    kms_calls, native_calls = len(f.kms.calls), len(f.native.calls)
    replay = h.post("/continuations", command, "historical-continuation")
    assert replay.status_code == 201 and replay.json() == response.json()
    assert actual.verification.permission_expires_at < now
    assert f.scenario.repository.records == before
    assert len(f.kms.calls) == kms_calls and len(f.native.calls) == native_calls
