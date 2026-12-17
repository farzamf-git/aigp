"""Controlled ordinary window boundaries and real source issuers; no AWS calls."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_approved_application_onboarding import (
    native_fixture,
    planned_operation,
)
from apps.console.api.tests.test_coordination_read_verifier import (
    NOW,
    Lambda,
    delegate,
    proof,
)
from apps.console.api.tests.test_native_coordination_owner import (
    GATEWAY,
    TOOL,
    NativeOwnerFixture,
)
from apps.console.api.tests.test_onboarding_coordination import (
    Scenario,
    assert_original_unchanged,
)
from aigp_console_api.onboarding import service as service_module
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationCurrentState,
    CoordinationOwnerEvidence,
    CoordinationOwnerGrant,
)
from aigp_console_api.onboarding.executor import OnboardingExecutor
from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS
from aigp_console_api.onboarding_contracts import (
    EffectRecord,
    ExecutionGrantRef,
    OnboardingPlan,
    canonical_bytes,
    content_digest,
)
from aigp_console_api.providers.aws import application_onboarding, coordination_owner
from aigp_console_api.providers.aws.application_onboarding import (
    NativeApplicationExecutionGrant,
    NativeEffectBridge,
)
from aigp_console_api.providers.aws.coordination_owner import (
    OWNER_EVIDENCE_KIND,
    NativeCoordinationOwnerStatement,
)
from aigp_console_api.providers.aws.coordination_read_verifier import NativeReadProof

WINDOW = timedelta(seconds=1200)


def fixed_clock(now):
    class Clock(datetime):
        @classmethod
        def now(cls, zone):
            assert zone == UTC
            return now

    return Clock


@pytest.fixture
def owner_fixture():
    fixture = NativeOwnerFixture()
    s = fixture.scenario
    prior_resolver = s.service.read_set_resolver

    def resolve(binding, subject):
        if subject.subject_kind in {"approved-coordination-policy", OWNER_EVIDENCE_KIND}:
            return fixture.port.resolve_read_subject(binding, subject)
        return prior_resolver(binding, subject)

    s.service.read_set_resolver = resolve
    s.coordination.owner_port = fixture.port
    return fixture


def ordinary_models(f):
    s = f.scenario
    review = f.port.review(s.binding, f.legacy, f.policy.acceptance_binding)
    selected = s.coordination.create_review(
        s.binding, s.user, "twenty-minute-review",
        s.review_envelope(legacy_target_identity=GATEWAY))
    plan = s.ready_plan(selected)
    owner_grant = f.port.authorize(s.binding, selected, plan, plan.effects[0], s.user)
    return (
        (CoordinationOwnerEvidence, review, "observed_at"),
        (CoordinationCurrentState,
         f.port.current(s.binding, selected,
                        s.authorize(plan, selected).model_copy(
                            update={"owner_grant": owner_grant}), plan),
         "observed_at"),
        (CoordinationOwnerGrant, owner_grant, "not_before"),
        (NativeReadProof, proof(), "observed_at"),
    )


@pytest.mark.parametrize("extra", [0, 1])
def test_all_ordinary_evidence_and_owner_permission_exact_twenty_minute_boundary(
    owner_fixture, extra
):
    assert ORDINARY_WORKFLOW_WINDOW_SECONDS == 1200
    for model, original, start in ordinary_models(owner_fixture):
        values = original.model_dump(mode="json")
        origin = getattr(original, start)
        values["expires_at"] = (origin + WINDOW + timedelta(microseconds=extra)).isoformat()
        if extra:
            with pytest.raises(ValidationError):
                model.model_validate(values)
        else:
            actual = model.model_validate(values)
            assert actual.expires_at - getattr(actual, start) == WINDOW


def test_native_owner_new_review_and_current_are_capped_by_actual_signed_expiry(
    owner_fixture, monkeypatch
):
    f, now = owner_fixture, datetime.now(UTC)
    statement = NativeCoordinationOwnerStatement.model_validate({
        **f.statement.model_dump(mode="json"),
        "schema_version": "aigp.coordination-owner-statement.v2",
        "owner_grant_ref": "owner-grant:controlled-twenty-minute-issuer",
        "not_before": now.isoformat(), "expires_at": (now + WINDOW).isoformat(),
    })
    f.replace_evidence(statement)
    monkeypatch.setattr(coordination_owner, "datetime", fixed_clock(now))
    s = f.scenario
    reviewed = f.port.review(s.binding, f.legacy, f.policy.acceptance_binding)
    assert reviewed.observed_at == now
    assert reviewed.expires_at == statement.expires_at
    review = s.coordination.create_review(
        s.binding, s.user, "twenty-minute-review",
        s.review_envelope(legacy_target_identity=GATEWAY))
    plan = s.ready_plan(review)
    grant = f.port.authorize(s.binding, review, plan, plan.effects[0], s.user)
    authorization = s.authorize(plan, review).model_copy(update={"owner_grant": grant})
    current = f.port.current(s.binding, review, authorization, plan)
    assert current.observed_at == now
    assert current.expires_at == statement.expires_at
    assert grant.expires_at <= min(plan.expires_at, reviewed.expires_at, statement.expires_at)
    assert_original_unchanged(s)


@pytest.mark.parametrize("extra", [0, 1])
def test_new_signed_statement_protocol_twenty_minute_boundary(owner_fixture, extra):
    f = owner_fixture
    values = {
        **f.statement.model_dump(mode="json"),
        "schema_version": "aigp.coordination-owner-statement.v2",
        "expires_at": (f.statement.not_before + WINDOW
                       + timedelta(microseconds=extra)).isoformat(),
    }
    if extra:
        with pytest.raises(ValidationError):
            NativeCoordinationOwnerStatement.model_validate(values)
    else:
        result = NativeCoordinationOwnerStatement.model_validate(values)
        assert result.expires_at - result.not_before == WINDOW


def test_historical_signed_protocol_bytes_keep_original_interval_and_expiry(owner_fixture):
    original = owner_fixture.statement
    values = {**original.model_dump(mode="json"),
              "schema_version": "aigp.coordination-owner-statement.v1",
              "expires_at": (original.not_before + timedelta(minutes=30)).isoformat()}
    retained = NativeCoordinationOwnerStatement.model_validate(values)
    before = canonical_bytes(retained)
    assert retained.schema_version == "aigp.coordination-owner-statement.v1"
    assert canonical_bytes(NativeCoordinationOwnerStatement.model_validate_json(before)) == before
    with pytest.raises(ValidationError):
        NativeCoordinationOwnerStatement.model_validate({
            **values, "schema_version": "aigp.coordination-owner-statement.v2"})


def test_new_publication_rejects_legacy_protocol_without_changing_registered_records(
    owner_fixture
):
    f = owner_fixture
    legacy = NativeCoordinationOwnerStatement.model_validate({
        **f.statement.model_dump(mode="json"),
        "schema_version": "aigp.coordination-owner-statement.v1",
        "owner_grant_ref": "owner-grant:unadmitted-legacy-protocol",
        "expires_at": (f.statement.not_before + timedelta(minutes=30)).isoformat(),
    })
    original_records = dict(f.scenario.repository.records)
    # Its actual locally signed original bytes still authenticate for historical
    # parsing. That path neither publishes nor renews the signed interval.
    archived = f.artifact(legacy)
    verified = f.port._verify_statement(
        f.scenario.binding, f.policy, archived, at=legacy.not_before)
    assert canonical_bytes(verified) == canonical_bytes(legacy)
    with pytest.raises(HTTPException):
        f.publish(legacy)
    assert f.scenario.repository.records == original_records


@pytest.mark.parametrize("age", [timedelta(seconds=60), WINDOW])
def test_original_expired_native_proof_is_not_renewed_by_new_maximum(age):
    original = proof().model_copy(update={"expires_at": NOW + age})
    reader = Lambda(canonical_bytes(original))
    target = delegate(reader, now=NOW + age)
    with pytest.raises(ValueError, match="unavailable"):
        target.verify(original.scope_ref, original.pin_ref, original.digest,
                      pin_digest=original.pin_digest)
    assert canonical_bytes(original) == reader.response


@pytest.mark.parametrize("extra", [0, 1])
def test_native_execution_permission_model_twenty_minute_boundary(extra):
    s = Scenario()
    origin = s.now
    values = {
        **s.old_grant.model_dump(mode="json"),
        "issuer_ref": "issuer:aigp-approved-application",
        "not_before": origin.isoformat(),
        "expires_at": (origin + WINDOW + timedelta(microseconds=extra)).isoformat(),
    }
    if extra:
        with pytest.raises(ValidationError):
            NativeApplicationExecutionGrant.model_validate(values)
    else:
        assert NativeApplicationExecutionGrant.model_validate(values).expires_at - origin == WINDOW


@pytest.mark.parametrize("extra", [0, 1])
def test_console_plan_model_twenty_minute_boundary(extra):
    s = Scenario()
    values = {
        **s.old_plan.model_dump(mode="json"),
        "issuer_ref": "issuer:aigp-console-onboarding",
        "expires_at": (s.old_plan.created_at + WINDOW
                       + timedelta(microseconds=extra)).isoformat(),
    }
    if extra:
        with pytest.raises(ValidationError):
            OnboardingPlan.model_validate(values)
    else:
        assert OnboardingPlan.model_validate(values).expires_at - s.old_plan.created_at == WINDOW


@pytest.mark.parametrize("identity_seconds", [None, 90, 0])
def test_actual_plan_and_native_grant_issuers_use_twenty_minutes_and_actual_identity_cap(
    monkeypatch, identity_seconds
):
    service, repository, user, composition, current, bindings, _, _, sources = native_fixture()
    now = datetime.now(UTC)
    monkeypatch.setattr(service_module, "datetime", fixed_clock(now))
    monkeypatch.setattr(application_onboarding, "datetime", fixed_clock(now))
    if identity_seconds is not None:
        user = replace(user, identity=user.identity.model_copy(
            update={"expires_at": now + timedelta(seconds=identity_seconds)}))
        current["user"] = user
    if identity_seconds == 0:
        with pytest.raises(HTTPException):
            planned_operation(service, repository, user, composition, bindings[0], sources[0])
        assert not any(kind == "operation" for _, kind, _ in repository.records)
        return
    operation = planned_operation(
        service, repository, user, composition, bindings[0], sources[0])
    plan = repository.get(operation.scope_ref, "plan", operation.plan_ref, OnboardingPlan)
    grant = repository.get(operation.scope_ref, "grant",
                           operation.execution_grant_ref, ExecutionGrantRef)
    assert plan.expires_at == now + WINDOW
    assert grant.expires_at == now + timedelta(
        seconds=1200 if identity_seconds is None else identity_seconds)
    assert grant.expires_at <= plan.expires_at


def test_larger_current_window_still_repeats_native_reads_and_rejects_drift(owner_fixture):
    f = owner_fixture
    f.current()
    calls = len(f.native.calls)
    f.native.views[TOOL]["CodeSha256"] = "unreviewed-source-change"
    with pytest.raises(ValueError):
        f.current()
    assert len(f.native.calls) > calls
    assert_original_unchanged(f.scenario)


def test_native_mutation_does_not_renew_original_expired_execution_permission(monkeypatch):
    service, repository, user, composition, current, bindings, _, _, sources = native_fixture()
    operation = planned_operation(
        service, repository, user, composition, bindings[0], sources[0])
    plan = repository.get(operation.scope_ref, "plan", operation.plan_ref, OnboardingPlan)
    original = repository.get(operation.scope_ref, "grant",
                              operation.execution_grant_ref, ExecutionGrantRef)
    # The historical record has a short actual interval, still permitted by the
    # new maximum. Its original expiry remains the boundary used at dispatch.
    grant = original.model_copy(update={"expires_at": original.not_before + timedelta(minutes=5)})
    before = canonical_bytes(grant)
    monkeypatch.setattr(application_onboarding, "datetime", fixed_clock(grant.expires_at))
    with pytest.raises(HTTPException):
        service.authority.authorize(
            grant, plan, plan.effects[0], bindings[0], mutation=True)
    assert canonical_bytes(grant) == before


def test_source_plan_validation_rejects_constructed_overlong_canonical_plan():
    service, repository, user, composition, current, bindings, _, _, sources = native_fixture()
    operation = planned_operation(
        service, repository, user, composition, bindings[0], sources[0])
    original = repository.get(operation.scope_ref, "plan", operation.plan_ref, OnboardingPlan)
    overlong = original.model_copy(update={
        "expires_at": original.created_at + WINDOW + timedelta(microseconds=1)})
    overlong = overlong.model_copy(update={"plan_digest": content_digest(overlong.content())})
    with pytest.raises(HTTPException):
        service.check_plan(overlong, bindings[0], user)


@pytest.mark.parametrize("variant", ["twenty", "over", "expired-original"])
def test_actual_native_readback_bridge_accepts_twenty_minutes_but_not_overlong_or_expired(
    monkeypatch, variant
):
    service, repository, user, composition, current, bindings, factory, _, sources = native_fixture()
    binding = bindings[0]
    operation = planned_operation(service, repository, user, composition, binding, sources[0])
    plan = repository.get(operation.scope_ref, "plan", operation.plan_ref, OnboardingPlan)
    planned = plan.effects[0]
    effect = EffectRecord(
        **service_module.header(operation.effect_refs[0], binding.scope_ref, operation.requested_by_ref),
        operation_ref=operation.ref, **planned.model_dump(exclude={"payload"}),
        target_epoch=planned.precondition.target_epoch + 1, state="dispatching")
    context = OnboardingExecutor(service)._context(
        binding, plan, operation, effect, service.adapters[planned.payload.kind], mutation=False)
    descriptor = composition.entry(binding)["descriptors"][planned.payload.kind]
    original_reader = descriptor["read_back"]

    def controlled_source_response(value):
        records = original_reader(value)
        observed = datetime.fromisoformat(records[0]["observed_at"])
        if variant == "expired-original":
            observed -= timedelta(minutes=10)
            expiry = observed + timedelta(minutes=5)
        else:
            expiry = observed + WINDOW + timedelta(microseconds=variant == "over")
        return [{**records[0], "observed_at": observed.isoformat(),
                 "expires_at": expiry.isoformat()}]

    monkeypatch.setitem(descriptor, "read_back", controlled_source_response)
    bridge = NativeEffectBridge(composition, planned.payload.kind)
    if variant == "twenty":
        records = bridge.read_back(context)
        assert records[0].expires_at - records[0].observed_at == WINDOW
    else:
        with pytest.raises(ValueError):
            bridge.read_back(context)
    assert factory.reads == [binding.scope_ref]
