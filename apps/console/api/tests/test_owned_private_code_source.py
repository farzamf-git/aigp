"""Actual local signatures and host manifest path; no native installation."""

from __future__ import annotations

from copy import deepcopy

import pytest
from fastapi import HTTPException

from apps.console.api.tests import test_native_coordination_owner as owner_fixture
from apps.console.api.tests import test_owned_runtime_continuation as runtime_fixture
from aigp_console_api.onboarding_contracts import canonical_bytes, content_digest
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.platform_onboarding import AwsPlatformConfiguration


def source_fixture(monkeypatch, *, mapped=True):
    fixture = runtime_fixture.before_fixture(monkeypatch)
    composition, binding = fixture.source_composition, fixture.source_binding
    entry = composition.entry(binding)
    policy = fixture.policy.model_copy(update={
        "acceptance_binding": owner_fixture.acceptance(binding),
    })
    values = owner_fixture.approved_with_policy(entry["approved"], policy).model_dump(mode="json")
    values["configuration"].setdefault("consumer_config", {}).setdefault(
        "native_acceptance", {})["freshness_seconds"] = 300
    values["configuration_digest"] = content_digest(values["configuration"])
    values["coordination_read_verifier"] = {
        "function_arn": runtime_fixture.VERIFIER_BASE + ":2",
        "inventory_digest": "sha256:" + "4" * 64,
    }
    previous = ApprovedApplicationAdapter.model_validate(values)
    current = runtime_fixture.target(previous)
    record = runtime_fixture.continuation(previous, current)
    profile = composition.configuration.model_dump(mode="json")
    profile["application_adapters"][0] = current.model_dump(mode="json")
    profile["coordination_runtime_continuations"] = (
        [record.model_dump(mode="json")] if mapped else [])
    composition.configuration = AwsPlatformConfiguration.model_validate(profile)
    entry["approved"] = current
    return fixture, composition, binding, entry, previous, current, record


def test_original_local_signed_manifest_is_returned_unchanged_for_explicit_private_code(monkeypatch):
    fixture, composition, binding, entry, previous, current, record = source_fixture(monkeypatch)
    original = fixture.manifest
    raw_manifest = composition.repository.get_artifact(binding.scope_ref, current.source.schema_manifest)
    raw_attestation = composition.repository.get_artifact(
        binding.scope_ref, current.source.source_model_attestation)
    original_records = deepcopy(composition.repository.records)
    actual = composition.manifest(binding, entry)
    assert canonical_bytes(actual) == canonical_bytes(original)
    assert actual.installed_package_digests[previous.installation.distribution] \
        == previous.installation.package_artifact_digest
    assert actual.installed_package_digests[previous.installation.distribution] \
        != current.installation.package_artifact_digest
    provenance = composition.source_package_binding(binding, entry)
    assert provenance == {
        "signed_schema_package_digest": previous.installation.package_artifact_digest,
        "current_installation_package_digest": current.installation.package_artifact_digest,
        "current_installation_tree_digest": current.installation.tree_digest,
        "current_approved_adapter_digest": content_digest(current),
        "owned_private_code_continuation_ref": record.continuation_ref,
    }
    assert composition.repository.records == original_records
    assert composition.repository.get_artifact(binding.scope_ref, current.source.schema_manifest) == raw_manifest
    assert composition.repository.get_artifact(
        binding.scope_ref, current.source.source_model_attestation) == raw_attestation
    assert fixture.source_kms.requests  # Genuine local ECDSA, controlled SDK-shaped client.


def test_private_target_without_owned_mapping_rejects_original_package_claim(monkeypatch):
    _, composition, binding, entry, _, current, _ = source_fixture(monkeypatch, mapped=False)
    assert composition.source_package_binding(binding, entry)[
        "signed_schema_package_digest"] == current.installation.package_artifact_digest
    with pytest.raises(ValueError, match="installed package"):
        composition.manifest(binding, entry)


@pytest.mark.parametrize("field", [
    "package_artifact_digest", "tree_digest", "source", "configuration",
    "policy", "scope", "adapter",
])
def test_mapping_cannot_rescue_a_rebound_or_unrelated_target(monkeypatch, field):
    _, composition, binding, entry, _, current, _ = source_fixture(monkeypatch)
    raw = current.model_dump(mode="json")
    if field in {"package_artifact_digest", "tree_digest"}:
        raw["installation"][field] = "sha256:" + "0" * 64
    elif field == "source":
        raw["source"]["repository_uri"] = "https://example.invalid/unapproved.git"
    elif field == "configuration":
        raw["configuration"]["unapproved_budget"] = 100
        raw["configuration_digest"] = content_digest(raw["configuration"])
    elif field == "policy":
        raw["coordination_policies"][0]["policy_ref"] = "coordination-policy:foreign"
    elif field == "scope":
        raw["scope_ref"] = "application-environment:foreign"
    else:
        raw["adapter_ref"] = "approved-application-adapter:foreign"
    with pytest.raises(ValueError):
        entry["approved"] = ApprovedApplicationAdapter.model_validate(raw)
        composition.manifest(binding, entry)


@pytest.mark.parametrize("field", ["source", "runtime", "wheel"])
def test_even_forged_rebound_whole_mapping_rejects_unapproved_source_or_code_delta(monkeypatch, field):
    _, composition, binding, entry, previous, current, record = source_fixture(monkeypatch)
    raw = current.model_dump(mode="json")
    if field == "source":
        raw["source"]["external_parameters"]["additional"] = "unapproved"
    elif field == "runtime":
        raw["configuration"]["runtime_bindings"]["new"] = "unapproved"
        raw["configuration_digest"] = content_digest(raw["configuration"])
    else:
        raw["installation"]["version"] = "unapproved"
    altered = ApprovedApplicationAdapter.model_validate(raw)
    rebound = runtime_fixture.continuation(previous, altered)
    # Even bypassing a profile construction via a model_copy cannot bypass the
    # dynamic whole-target validation at the genuine manifest consumer.
    composition.configuration = composition.configuration.model_copy(update={
        "coordination_runtime_continuations": (rebound,),
    })
    entry["approved"] = altered
    with pytest.raises(ValueError):
        composition.manifest(binding, entry)
    assert record.previous_approved_adapter_digest == content_digest(previous)


def test_owned_private_code_never_bypasses_source_signature_revocation(monkeypatch):
    fixture, composition, binding, entry, _, _, _ = source_fixture(monkeypatch)
    fixture.source_kms.enabled = False
    with pytest.raises(ValueError):
        composition.manifest(binding, entry)


def test_approval_current_source_uses_same_strict_mapping_then_revocation_stops_dispatch(monkeypatch):
    fixture, composition, binding, entry, _, _, _ = source_fixture(monkeypatch)
    service, repository = composition.service, composition.repository
    # The original public native host approval/source gate calls manifest(),
    # sharing the exact mapping and ECDSA validation above.
    composition.service.authority._current_source(binding, entry)
    fixture.source_kms.enabled = False
    with pytest.raises(HTTPException) as failure:
        composition.service.authority._current_source(binding, entry)
    assert failure.value.status_code == 403
    assert service.repository is repository


def test_legacy_current_package_path_stays_literal_without_continuation(monkeypatch):
    fixture, composition, binding, entry, previous, _, _ = source_fixture(monkeypatch)
    entry["approved"] = previous
    composition.configuration = composition.configuration.model_copy(update={
        "coordination_runtime_continuations": (),
    })
    assert composition.source_package_binding(binding, entry)[
        "signed_schema_package_digest"] == previous.installation.package_artifact_digest
    assert canonical_bytes(composition.manifest(binding, entry)) == canonical_bytes(fixture.manifest)
