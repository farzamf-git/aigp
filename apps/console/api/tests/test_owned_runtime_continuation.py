"""Controlled whole-value continuation tests; no AWS or business certification."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests import test_native_coordination_owner as owner_fixture
from apps.console.api.tests.test_onboarding_coordination import assert_original_unchanged
from aigp_console_api.onboarding_contracts import canonical_bytes, content_digest
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.coordination_runtime_continuation import (
    ApprovedCoordinationRuntimeContinuation,
)
from aigp_console_api.providers.aws.platform_onboarding import AwsPlatformConfiguration

VERIFIER_BASE = "arn:aws:lambda:us-west-2:123456789012:function:controlled-native-reader"
DIGESTS = {name: "sha256:" + digit * 64
           for name, digit in (("api", "1"), ("worker", "2"), ("verifier", "3"))}


def before_fixture(monkeypatch):
    original = owner_fixture.approved_with_policy

    def approved(base, policy):
        value = original(base, policy).model_dump(mode="json")
        value["configuration"].setdefault("consumer_config", {}).setdefault(
            "native_acceptance", {})["freshness_seconds"] = 300
        value["configuration_digest"] = content_digest(value["configuration"])
        value["coordination_read_verifier"] = {
            "function_arn": VERIFIER_BASE + ":2", "inventory_digest": "sha256:" + "4" * 64,
        }
        return ApprovedApplicationAdapter.model_validate(value)

    monkeypatch.setattr(owner_fixture, "approved_with_policy", approved)
    return owner_fixture.NativeOwnerFixture()


def target(previous):
    values = previous.model_dump(mode="json")
    values["configuration"]["consumer_config"]["native_acceptance"]["freshness_seconds"] = 1200
    values["configuration_digest"] = content_digest(values["configuration"])
    values["installation"]["package_artifact_digest"] = "sha256:" + "5" * 64
    values["installation"]["tree_digest"] = "sha256:" + "6" * 64
    # Synthetic controlled qualified version, not an actual native selection.
    values["coordination_read_verifier"]["function_arn"] = VERIFIER_BASE + ":8"
    return ApprovedApplicationAdapter.model_validate(values)


def continuation(previous, current):
    return ApprovedCoordinationRuntimeContinuation(
        continuation_ref="coordination-runtime-continuation:controlled-shapes-only",
        scope_ref=previous.scope_ref, adapter_ref=previous.adapter_ref,
        policy_ref=previous.coordination_policies[0].policy_ref,
        previous_approved_adapter=previous,
        previous_approved_adapter_digest=content_digest(previous),
        current_approved_adapter_digest=content_digest(current),
        private_package_artifact_digest=current.installation.package_artifact_digest,
        private_installation_tree_digest=current.installation.tree_digest,
        native_read_verifier_function_arn=current.coordination_read_verifier.function_arn,
        runtime_artifact_digests=DIGESTS, private_layer_artifact_digest="sha256:" + "7" * 64,
    )


def test_pure_builder_derives_the_whole_typed_digest_not_configuration_digest(monkeypatch):
    fixture = before_fixture(monkeypatch)
    current = target(fixture.approved)
    value = ApprovedCoordinationRuntimeContinuation.for_target(
        fixture.approved, current, policy_ref=fixture.policy.policy_ref,
        continuation_ref="coordination-runtime-continuation:controlled-builder-only",
        runtime_artifact_digests=DIGESTS, private_layer_artifact_digest="sha256:" + "7" * 64,
    )
    assert value.current_approved_adapter_digest == content_digest(current)
    assert value.current_approved_adapter_digest != current.configuration_digest
    assert value.previous_approved_adapter_digest == content_digest(fixture.approved)
    with pytest.raises(ValueError, match="typed predecessor"):
        ApprovedCoordinationRuntimeContinuation.for_target(
            {"verified": True}, current, policy_ref=fixture.policy.policy_ref,
            continuation_ref=value.continuation_ref,
            runtime_artifact_digests=DIGESTS, private_layer_artifact_digest=value.private_layer_artifact_digest,
        )


def changed_entry(fixture, current, records=()):
    fixture.approved = current
    fixture.entry["approved"] = current
    fixture.composition.configuration = SimpleNamespace(coordination_runtime_continuations=records)


def test_whole_new_runtime_requires_explicit_owned_continuation(monkeypatch):
    fixture = before_fixture(monkeypatch)
    previous = fixture.approved
    original_records = deepcopy(fixture.scenario.repository.records)
    current = target(previous)
    assert content_digest(previous) != content_digest(current)
    changed_entry(fixture, current)
    with pytest.raises(HTTPException) as failure:
        fixture.current()
    assert failure.value.status_code == 409
    assert failure.value.detail["code"] == "maintenance_receipt_ineligible"
    assert fixture.scenario.repository.records == original_records
    assert_original_unchanged(fixture.scenario)


def test_owned_continuation_preserves_original_release_and_current_read_authority(monkeypatch):
    fixture = before_fixture(monkeypatch)
    previous = fixture.approved
    current = target(previous)
    record = continuation(previous, current)
    originals = deepcopy(fixture.scenario.repository.records)
    release_bytes = canonical_bytes(fixture.release)
    changed_entry(fixture, current, (record,))
    statement, _, _, _ = fixture.current()
    assert statement.maintenance_verification_ref == fixture.release.ref
    assert record.maintenance_configuration_digest(current, fixture.policy.policy_ref) == content_digest(previous)
    assert fixture.release.verification.configuration_digest == content_digest(previous)
    assert canonical_bytes(fixture.release) == release_bytes
    assert fixture.scenario.repository.records == originals
    assert {call[0] for call in fixture.native.calls} == {
        "get_function_configuration", "get_gateway", "describe_user_pool_client", "get_item"}
    assert_original_unchanged(fixture.scenario)


@pytest.mark.parametrize("field", [
    "allowed_actions", "allowed_owners", "parent_read_set_refs",
    "scope_ref", "installation", "configuration", "coordination_policies",
    "native_permissions", "verifier-inventory", "verifier-foreign", "verifier-unqualified",
])
def test_even_a_rebound_target_cannot_allow_other_whole_value_deltas(monkeypatch, field):
    fixture = before_fixture(monkeypatch)
    previous, current = fixture.approved, target(fixture.approved)
    raw = current.model_dump(mode="json")
    if field in {"allowed_actions", "allowed_owners", "parent_read_set_refs"}:
        raw[field].append("unapproved:additional-value")
    elif field == "scope_ref":
        raw[field] = "application-environment:foreign"
    elif field == "installation":
        raw[field]["version"] = "unapproved-release"
    elif field == "configuration":
        raw[field]["other_budget_or_timeout"] = 900
        raw["configuration_digest"] = content_digest(raw["configuration"])
    elif field == "coordination_policies":
        raw[field][0]["owner_ref"] = "owner:foreign"
    elif field == "native_permissions":
        raw[field][0]["actions"].append("lambda:InvokeFunction")
    elif field == "verifier-inventory":
        raw["coordination_read_verifier"]["inventory_digest"] = "sha256:" + "8" * 64
    elif field == "verifier-foreign":
        raw["coordination_read_verifier"]["function_arn"] = VERIFIER_BASE.replace(
            "123456789012", "999999999999") + ":8"
    else:
        raw["coordination_read_verifier"]["function_arn"] = VERIFIER_BASE + ":$LATEST"
    with pytest.raises(ValueError):
        changed = ApprovedApplicationAdapter.model_validate(raw)
        record = continuation(previous, changed)
        record.maintenance_configuration_digest(changed, fixture.policy.policy_ref)
    assert_original_unchanged(fixture.scenario)


@pytest.mark.parametrize("field,value", [
    ("current_approved_adapter_digest", "sha256:" + "0" * 64),
    ("previous_approved_adapter_digest", "sha256:" + "0" * 64),
    ("scope_ref", "application-environment:foreign"),
    ("policy_ref", "coordination-policy:foreign"),
    ("private_package_artifact_digest", "sha256:" + "0" * 64),
    ("private_installation_tree_digest", "sha256:" + "0" * 64),
    ("runtime_artifact_digests", {"api": DIGESTS["api"]}),
])
def test_forged_or_incomplete_mapping_is_never_a_receipt_override(monkeypatch, field, value):
    fixture = before_fixture(monkeypatch)
    current = target(fixture.approved)
    values = continuation(fixture.approved, current).model_dump(mode="json")
    values[field] = value
    with pytest.raises(ValueError):
        record = ApprovedCoordinationRuntimeContinuation.model_validate(values)
        record.maintenance_configuration_digest(current, fixture.policy.policy_ref)


@pytest.mark.parametrize("window", [1199, 1201, True, 300])
def test_continuation_delta_is_exactly_twenty_not_an_arbitrary_policy_change(monkeypatch, window):
    fixture = before_fixture(monkeypatch)
    raw = target(fixture.approved).model_dump(mode="json")
    raw["configuration"]["consumer_config"]["native_acceptance"]["freshness_seconds"] = window
    raw["configuration_digest"] = content_digest(raw["configuration"])
    current = ApprovedApplicationAdapter.model_validate(raw)
    record = continuation(fixture.approved, current)
    with pytest.raises(ValueError, match="300→1200"):
        record.maintenance_configuration_digest(current, fixture.policy.policy_ref)


def test_continuation_does_not_bypass_changed_native_state_or_expired_signature(monkeypatch):
    fixture = before_fixture(monkeypatch)
    previous, current = fixture.approved, target(fixture.approved)
    changed_entry(fixture, current, (continuation(previous, current),))
    fixture.native.views[owner_fixture.WRITER]["Environment"] = {"Variables": {"MODE": "unapproved"}}
    with pytest.raises(ValueError):
        fixture.current()
    fixture.native.views[owner_fixture.WRITER]["Environment"] = {"Variables": {"MODE": "reviewed"}}
    fixture.replace_evidence(fixture.statement.model_copy(update={
        "expires_at": fixture.statement.not_before,
    }))
    with pytest.raises(ValueError):
        fixture.current()
    assert_original_unchanged(fixture.scenario)


def test_owned_profile_mapping_is_unique_and_absent_historical_field_is_omitted(monkeypatch):
    fixture = before_fixture(monkeypatch)
    config = fixture.source_composition.configuration
    assert "coordination_runtime_continuations" not in config.model_dump(mode="json")
    previous, current = fixture.approved, target(fixture.approved)
    record = continuation(previous, current)
    values = config.model_dump(mode="json")
    # The normal source fixture and the coordination fixture use different
    # controlled application identities. Make this test's owned profile select
    # the exact coordination scope explicitly; no production profile is altered.
    values["profiles"] = [values["profiles"][0]]
    values["profiles"][0]["allocation_policy"].update(
        application_ref=current.application_ref, environment=current.environment,
        scope_ref=current.scope_ref,
    )
    values["application_adapters"] = [current.model_dump(mode="json")]
    values["coordination_runtime_continuations"] = [record.model_dump(mode="json")]
    selected = AwsPlatformConfiguration.model_validate(values)
    assert selected.coordination_runtime_continuations[0].current_approved_adapter_digest == content_digest(current)
    values["coordination_runtime_continuations"].append(record.model_dump(mode="json"))
    with pytest.raises(ValidationError, match="unique"):
        AwsPlatformConfiguration.model_validate(values)
