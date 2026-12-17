"""Closed approved-native failure hook conformance, using controlled providers."""

from datetime import UTC, datetime, timedelta

import pytest

from apps.console.api.tests.test_approved_application_onboarding import (
    ControlledFactory,
    native_fixture,
    planned_operation,
)
from aigp_console_api.onboarding.executor import Failed, OnboardingExecutor
from aigp_console_api.onboarding_contracts import (
    EffectRecord,
    TerminalFailureRecord,
)


def native_failure(context):
    operation, effect, plan = context["operation"], context["effect"], context["plan"]
    now = datetime.now(UTC)
    return dict(
        schema_version="aigp.provider-terminal-failure.v1",
        scope_ref=context["binding"]["scope_ref"], operation_ref=operation["ref"],
        effect_ref=effect["ref"], plan_ref=plan["ref"], plan_digest=plan["plan_digest"],
        command_digest=operation["command_digest"], target_binding_ref=effect["target_binding_ref"],
        target_epoch=effect["target_epoch"], desired_postcondition_digest=effect["desired_postcondition_digest"],
        owner=effect["owner"], adapter_ref=effect["adapter_ref"], adapter_version=effect["adapter_version"],
        native_operation_ref="native:original-request", reason_code="provider_denied", source="controlled-native",
        observed_at=now.isoformat(), expires_at=(now + timedelta(seconds=120)).isoformat(),
        owner_obligations_resolved=True, accounting_obligations_resolved=True,
        evidence={"original_request_ref": "native:original-request",
                  "owner_resolution_ref": "owner-resolution:controlled",
                  "accounting_resolution_ref": "accounting-resolution:controlled"},
    )


def configure_failure(monkeypatch, reader=native_failure):
    original = ControlledFactory.__call__

    def factory(self, approved):
        hooks = original(self, approved)
        descriptor = hooks["effects"]["approved-native"]
        descriptor["read_back_failure"] = reader
        descriptor["start"] = lambda _: {"state": "failed", "reason_code": "provider_denied"}
        return hooks

    monkeypatch.setattr(ControlledFactory, "__call__", factory)


def test_optional_native_failure_hook_publishes_separate_exact_scoped_evidence(monkeypatch):
    configure_failure(monkeypatch)
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture()
    binding = bindings[0]
    admission = service.summary(binding)["admission"]
    operation = planned_operation(service, repo, user, composition, binding, sources[0], purpose="activation")
    result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    assert result.state == "failed"
    effect = repo.get(binding.scope_ref, "effect", result.effect_refs[0], EffectRecord)
    proof = repo.get(binding.scope_ref, "terminal-failure", effect.failure_verification_ref, TerminalFailureRecord)
    assert proof.observation.scope_ref == binding.scope_ref
    assert proof.evidence_artifact == effect.failure_evidence_artifact
    assert factory.reads == []  # Success read_back is not consulted for failure.
    assert effect.verification_refs == () and effect.postcondition_digest is None
    assert service.summary(binding)["admission"] == admission
    assert service.artifact(binding, proof.evidence_artifact.artifact_ref, user)


@pytest.mark.parametrize("reader", [
    lambda _: None,
    lambda _: {"outcome": "failed", "evidence": {"reason": "success-proof-unavailable"}},
    lambda c: {**native_failure(c), "unexpected": "field"},
    lambda c: {**native_failure(c), "evidence": {"client_secret": "must-not-publish"}},
])
def test_native_missing_malformed_or_secret_failure_proof_stays_uncertain(monkeypatch, reader):
    configure_failure(monkeypatch, reader)
    service, repo, user, composition, _, bindings, _, _, sources = native_fixture()
    binding = bindings[0]
    operation = planned_operation(service, repo, user, composition, binding, sources[0])
    result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
    assert result.state == "reconciliation_required"
    assert repo.list(binding.scope_ref, "terminal-failure", TerminalFailureRecord) == []


def test_native_failure_descriptor_requires_optional_hook_to_be_callable(monkeypatch):
    configure_failure(monkeypatch, "not-a-callable")
    with pytest.raises(ValueError, match="exact reviewed authority"):
        native_fixture()


def test_native_failure_status_is_closed_and_never_accepts_exception_payloads():
    service, _, _, _, _, bindings, _, _, _ = native_fixture()
    bridge = service.adapters["approved-native"].adapter
    assert bridge._status({"state": "failed", "reason_code": "provider_denied"}) == Failed("provider_denied")
    for value in (
        {"state": "failed", "reason_code": "provider_denied", "response": "payload"},
        {"state": "failed", "reason_code": None},
        {"state": "failed", "reason_code": "secret body goes here"},
    ):
        with pytest.raises(ValueError):
            bridge._status(value)
    assert bridge.descriptor(bindings[0]).get("read_back_failure") is None
