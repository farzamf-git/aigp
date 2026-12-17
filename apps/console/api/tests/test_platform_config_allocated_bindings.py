"""Offline candidate compatibility with allocated scopes, never live admission."""
from __future__ import annotations

import hashlib
import importlib.util
import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aigp_console_api.onboarding.canonical import canonical_bytes
from aigp_console_api.onboarding.platform import ApprovedRegistrationProfile, ApprovedService
from aigp_console_api.onboarding_contracts import AllocationPolicy, EnvironmentBinding
from aigp_console_api.providers.aws.platform_onboarding import MAX_BYTES, AwsPlatformConfiguration

SPEC = importlib.util.spec_from_file_location(
    "allocated_bindings_platform_config", Path(__file__).resolve().parents[2] / "infra/tools/platform_config.py")
tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = tool
SPEC.loader.exec_module(tool)
DIGEST = "sha256:" + "1" * 64
STAMP = datetime(2026, 1, 1, tzinfo=UTC)


def configuration():
    policy = AllocationPolicy(
        policy_ref="allocation-policy:test", organisation_ref="organisation:test",
        application_ref="application:test", environment="environment:test",
        scope_ref="application-environment:test", security_domain_ref="security-domain:test",
        permitted_owner_refs=("owner:test",), permitted_repository_refs=("repository:test",),
        permitted_data_classification_refs=("classification:test",),
        platform_baseline_ref="baseline:test@1", platform_baseline_version=1,
        platform_baseline_digest=DIGEST, source_policy_ref="source-policy:test",
    )
    return AwsPlatformConfiguration(profiles=(ApprovedRegistrationProfile(
        allocation_policy=policy, source_revision="1" * 40, sdk_release_ref="release:test",
        services=(ApprovedService(service_ref="service:test", owner="registry", display_name="Test",
                                  configuration_digest=DIGEST, policy_ref="service-policy:test"),),
    ),))


def binding():
    policy = configuration().profiles[0].allocation_policy
    return EnvironmentBinding(
        ref="environment-binding:" + hashlib.sha256(policy.scope_ref.encode()).hexdigest(),
        scope_ref=policy.scope_ref, created_at=STAMP, updated_at=STAMP,
        created_by_ref="principal:test", updated_by_ref="principal:test",
        application_ref=policy.application_ref, environment=policy.environment,
        environment_policy_ref=policy.policy_ref, security_domain_ref=policy.security_domain_ref,
        platform_baseline_ref=policy.platform_baseline_ref,
        platform_baseline_version=policy.platform_baseline_version,
        platform_baseline_digest=policy.platform_baseline_digest,
        application_baseline_ref=policy.platform_baseline_ref, application_baseline_version=1,
        application_baseline_digest=DIGEST, source_policy_ref=policy.source_policy_ref,
        admission_ref="admission:test",
    )


def inputs(tmp_path, snapshot=None):
    source, allocated = tmp_path / "configuration.json", tmp_path / "bindings.json"
    source.write_bytes(canonical_bytes(configuration()))
    allocated.write_bytes(canonical_bytes(snapshot if snapshot is not None else {
        "schema_version": "aigp.platform-registration.allocated-bindings.v1",
        "bindings": [binding().model_dump(mode="json")],
    }))
    return source, allocated


@pytest.mark.parametrize("field,value", [
    ("platform_baseline_ref", "baseline:test@3"),
    ("platform_baseline_version", 3),
    ("platform_baseline_digest", "sha256:" + "3" * 64),
    ("security_domain_ref", "security-domain:other"),
    ("environment_policy_ref", "allocation-policy:other"),
    ("source_policy_ref", "source-policy:other"),
    ("application_ref", "application:other"),
    ("environment", "environment:other"),
    ("scope_ref", "application-environment:other"),
])
def test_each_allocated_binding_mismatch_fails_before_candidate_output(tmp_path, field, value):
    record = binding().model_dump(mode="json")
    record[field] = value
    if field == "scope_ref":
        record["ref"] = "environment-binding:" + hashlib.sha256(value.encode()).hexdigest()
    source, allocated = inputs(tmp_path, {
        "schema_version": "aigp.platform-registration.allocated-bindings.v1", "bindings": [record],
    })
    output = tmp_path / "never"
    with pytest.raises(ValueError, match="incompatible"):
        tool.prepare(source=source, output=output, bucket="private-manifest", allocated_bindings=allocated)
    assert not output.exists()
    assert record[field] == value


def test_regression_new_profile_cannot_reinterpret_preserved_old_binding(tmp_path):
    source, allocated = inputs(tmp_path)
    candidate = configuration().model_dump(mode="json")
    policy = candidate["profiles"][0]["allocation_policy"]
    policy.update(platform_baseline_ref="baseline:test@3", platform_baseline_version=3,
                  platform_baseline_digest="sha256:" + "3" * 64)
    source.write_bytes(canonical_bytes(candidate))
    before_source, before_binding = source.read_bytes(), allocated.read_bytes()
    with pytest.raises(ValueError, match="registration_profile_changed"):
        tool.prepare(source=source, output=tmp_path / "never", bucket="private-manifest",
                     allocated_bindings=allocated)
    assert source.read_bytes() == before_source
    assert allocated.read_bytes() == before_binding
    assert not (tmp_path / "never").exists()


@pytest.mark.parametrize("mutate", [
    lambda value: value.update(extra=True),
    lambda value: value.pop("schema_version"),
    lambda value: value.update(schema_version="aigp.platform-registration.allocated-bindings.v2"),
    lambda value: value.update(bindings=[]),
    lambda value: value.update(bindings=[value["bindings"][0]] * 129),
    lambda value: value["bindings"][0].update(extra=True),
    lambda value: value["bindings"][0].update(platform_baseline_version=0),
    lambda value: value["bindings"][0].update(ref="environment-binding:wrong"),
    lambda value: value.update(bindings=[value["bindings"][0], deepcopy(value["bindings"][0])]),
])
def test_closed_bounded_and_unique_snapshot_rejects_before_output(tmp_path, mutate):
    snapshot = {"schema_version": "aigp.platform-registration.allocated-bindings.v1",
                "bindings": [binding().model_dump(mode="json")]}
    mutate(snapshot)
    source, allocated = inputs(tmp_path, snapshot)
    with pytest.raises(ValueError, match="closed bounded schema"):
        tool.prepare(source=source, output=tmp_path / "never", bucket="private-manifest",
                     allocated_bindings=allocated)
    assert not (tmp_path / "never").exists()


def test_duplicate_composite_or_scope_with_other_ref_cannot_hide_conflicts(tmp_path):
    snapshot = {"schema_version": "aigp.platform-registration.allocated-bindings.v1",
                "bindings": [binding().model_dump(mode="json")]}
    other = deepcopy(snapshot["bindings"][0])
    other["scope_ref"] = "application-environment:second"
    other["ref"] = "environment-binding:" + hashlib.sha256(other["scope_ref"].encode()).hexdigest()
    snapshot["bindings"].append(other)
    source, allocated = inputs(tmp_path, snapshot)
    with pytest.raises(ValueError, match="closed bounded schema"):
        tool.prepare(source=source, output=tmp_path / "never", bucket="private-manifest",
                     allocated_bindings=allocated)
    assert not (tmp_path / "never").exists()


@pytest.mark.parametrize("raw", [
    b'{"schema_version":"aigp.platform-registration.allocated-bindings.v1","bindings":[],"bindings":[]}',
    b" " * (MAX_BYTES + 1),
    b'{"schema_version":"aigp.platform-registration.allocated-bindings.v1","bindings":NaN}',
])
def test_duplicate_nonfinite_and_oversized_json_rejects_before_output(tmp_path, raw):
    source, allocated = inputs(tmp_path)
    allocated.write_bytes(raw)
    with pytest.raises(ValueError, match="closed bounded schema"):
        tool.prepare(source=source, output=tmp_path / "never", bucket="private-manifest",
                     allocated_bindings=allocated)
    assert not (tmp_path / "never").exists()


def test_compatible_snapshot_does_not_change_candidate_bytes_digest_or_source(tmp_path):
    source, allocated = inputs(tmp_path)
    original_configuration, original_snapshot = source.read_bytes(), allocated.read_bytes()
    legacy = tool.prepare(source=source, output=tmp_path / "legacy", bucket="private-manifest")
    checked = tool.prepare(source=source, output=tmp_path / "checked", bucket="private-manifest",
                           allocated_bindings=allocated)
    assert (tmp_path / "legacy/onboarding-configuration.json").read_bytes() == (
        tmp_path / "checked/onboarding-configuration.json").read_bytes()
    assert checked["sha256"] == legacy["sha256"]
    assert checked["key"] == legacy["key"]
    assert source.read_bytes() == original_configuration
    assert allocated.read_bytes() == original_snapshot
    assert "allocated_bindings_compatibility" not in legacy
    compatibility = checked["allocated_bindings_compatibility"]
    assert compatibility["bindings_checked"] == 1
    assert compatibility["sha256"] == hashlib.sha256(original_snapshot).hexdigest()
    assert compatibility["evidence_class"] == "offline-supplied-binding-snapshot"
    assert compatibility["provider_calls"] == 0
    assert "No live compatibility" in compatibility["coverage"]
    assert {key: value for key, value in checked.items()
            if key not in ("configuration", "allocated_bindings_compatibility")} == {
        key: value for key, value in legacy.items() if key != "configuration"}


def test_legacy_omitted_and_explicit_none_have_identical_receipt_semantics(tmp_path):
    source, _ = inputs(tmp_path)
    omitted = tool.prepare(source=source, output=tmp_path / "omitted", bucket="private-manifest")
    explicit = tool.prepare(source=source, output=tmp_path / "explicit", bucket="private-manifest",
                            allocated_bindings=None)
    assert set(omitted) == {
        "schema_version", "source", "configuration", "sha256", "size_bytes", "bucket",
        "key", "factory", "upload", "version_id", "profiles", "coverage",
    }
    assert {key: value for key, value in omitted.items() if key != "configuration"} == {
        key: value for key, value in explicit.items() if key != "configuration"}
