"""Controlled platform catalogue tests; no cloud/runtime certification claims."""

from __future__ import annotations

import asyncio
import hashlib
import io
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import IdentityProviderKind, PrincipalIdentity, PrincipalType
from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.test_onboarding_lifecycle import second_approver
from aigp_console_api.auth import ConsolePrincipal, DevelopmentPrincipalResolver
from aigp_console_api.onboarding.executor import OnboardingExecutor
from aigp_console_api.onboarding.platform import (
    ACTION,
    ApprovedRegistrationProfile,
    ApprovedService,
    PlatformConfiguration,
    PlatformRegistrationComposition,
    RegisteredService,
    RegistrationInputPayload,
    entry_ref,
    registration_configuration_digest,
)
from aigp_console_api.onboarding.routes import register_onboarding_routes
from aigp_console_api.onboarding.service import OnboardingService
from aigp_console_api.onboarding_contracts import (
    AllocationPayload,
    AllocationPolicy,
    ApplicationWorkspaceMetadata,
    ApplyPayload,
    ApprovalPayload,
    MutationEnvelope,
    PlanCreatePayload,
    canonical_bytes,
    content_digest,
)
from aigp_console_api.onboarding_repository import MemoryOnboardingRepository
from aigp_console_api.operations_contracts import (
    AssetOwnership,
    InventorySnapshot,
    ResourceInstance,
)
from aigp_console_api.providers.aws.platform_onboarding import (
    AwsPlatformConfiguration,
    CognitoCurrentPrincipal,
    configured_reference,
    load_configuration,
)

DIGEST = "sha256:" + "1" * 64


def principal(actions="*", scopes="*", subject="operator"):
    return asyncio.run(DevelopmentPrincipalResolver()(actions=actions, scopes=scopes, subject=subject))


def envelope(model, payload, *, revision=0, subject=None):
    return MutationEnvelope[model](schema_version="aigp.onboarding.v1",
                                  expected_revision=revision, subject_ref=subject, payload=payload)


def config():
    return PlatformConfiguration(profiles=tuple(ApprovedRegistrationProfile(
        allocation_policy=AllocationPolicy(
            policy_ref=f"policy:{name}", organisation_ref="organisation:platform",
            environment="environment:acceptance", security_domain_ref="security-domain:local",
            permitted_owner_refs=("owner:platform",), permitted_repository_refs=("repository:platform",),
            permitted_data_classification_refs=("classification:synthetic",),
            platform_baseline_ref="control:platform", platform_baseline_version=1,
            platform_baseline_digest=DIGEST, source_policy_ref="source-policy:approved-registration-metadata",
            application_ref=f"application:{name}", scope_ref=f"application-environment:{name}",
        ),
        source_revision="1" * 40, sdk_release_ref="sdk:aigp-python@0.3.0",
        services=(
            ApprovedService(service_ref="service:shared-registry", owner="registry",
                            display_name="Shared registry", provider_binding_ref="binding:registry",
                            configuration_digest=DIGEST, policy_ref="policy:shared-registry"),
            ApprovedService(service_ref="service:gateway", owner="gateway",
                            display_name="Gateway", configuration_digest=DIGEST,
                            policy_ref="policy:gateway"),
        ),
    ) for name in ("first", "second")))


@pytest.mark.parametrize("runtime_count", [0, 1])
def test_presentation_defaults_preserve_legacy_aws_registration_authority_digest(runtime_count):
    legacy = config().model_dump(mode="json")
    legacy["lambda_runtime_bindings"] = [{
        "binding_ref": "runtime-binding:first", "application_ref": "application:first",
        "environment": "environment:acceptance", "scope_ref": "application-environment:first",
        "qualified_function_arn": "arn:aws:lambda:us-west-2:123456789012:function:approved:1",
        "code_sha256": "A" * 43 + "=", "configuration_digest": DIGEST,
        "owner_ref": "owner:platform", "freshness_seconds": 120, "metric_window_seconds": 3600,
    }] * runtime_count
    configuration = AwsPlatformConfiguration.model_validate(legacy)
    assert registration_configuration_digest(configuration) == content_digest(legacy)
    # Integrity of the complete deployment artifact remains separately bound.
    assert content_digest(configuration) != content_digest(legacy)


def test_inventory_refresh_preserves_registration_authority_but_profile_changes_do_not():
    before = AwsPlatformConfiguration.model_validate(config().model_dump(mode="json"))
    ownership = AssetOwnership(project="AIGP", layer="platform", purpose="operational",
        source_ref="stack:approved", tags={"aigp:project": "AIGP"})
    stamp = datetime.now(UTC)
    resource = ResourceInstance(resource_ref="resource:gateway", capability="gateway",
        group_id="control_plane", label="Platform gateway", application_ref="application:first",
        environment="environment:acceptance", instance_kind="registered-resource", status="registered",
        status_source="aws:reviewed-platform-inventory", ownership=ownership,
        inventory=InventorySnapshot(source_ref="stack:approved", observed_at=stamp,
            expires_at=stamp + timedelta(hours=1), infrastructure_status="ready",
            resource_type="AWS::ApiGatewayV2::Api"))
    updated = before.model_copy(update={"resource_inventory": (resource,),
        "application_ownership": {"application:first": ownership}})
    assert registration_configuration_digest(updated) == registration_configuration_digest(before)
    assert content_digest(updated) != content_digest(before)
    changed = updated.model_dump(mode="json")
    changed["profiles"][0]["services"][0]["configuration_digest"] = "sha256:" + "2" * 64
    assert registration_configuration_digest(AwsPlatformConfiguration.model_validate(changed)) != \
        registration_configuration_digest(before)
    changed = updated.model_dump(mode="json")
    changed["profiles"][0]["source_revision"] = "2" * 40
    assert registration_configuration_digest(AwsPlatformConfiguration.model_validate(changed)) != \
        registration_configuration_digest(before)
    changed = updated.model_dump(mode="json")
    changed["actor_usernames"] = {"actor:current": "reviewed-actor"}
    assert registration_configuration_digest(AwsPlatformConfiguration.model_validate(changed)) != \
        registration_configuration_digest(before)


def test_base_platform_configuration_retains_its_original_digest_semantics():
    base = config()
    assert registration_configuration_digest(base) == content_digest(base)


def fixture():
    configuration = config()
    repo = MemoryOnboardingRepository()
    user = principal()
    service = OnboardingService(repo, policies=tuple(item.allocation_policy for item in configuration.profiles))
    current = {"user": user}
    composition = PlatformRegistrationComposition(
        service, configuration, principal_resolver=lambda _identity: current["user"])
    bindings = []
    for profile in configuration.profiles:
        policy = profile.allocation_policy
        application = service.allocate(user, policy.application_ref, envelope(AllocationPayload, {
            "organisation_ref": policy.organisation_ref, "display_name": policy.application_ref,
            "use_case_ref": "use-case:generic", "owner_ref": "owner:platform",
            "security_domain_ref": policy.security_domain_ref, "data_classification_ref": "classification:synthetic",
            "source_repository_ref": "repository:platform", "environment_refs": [policy.environment],
            "allocation_policy_refs": [policy.policy_ref],
        }))
        bindings.append(service.resolve_scope(application.application_ref, policy.environment, user))
    return service, repo, user, composition, current, bindings


def approved_operation(service, user, composition, binding):
    prepared = composition.prepare(binding, user, "prepare", envelope(
        RegistrationInputPayload, {"service_refs": ["service:shared-registry", "service:gateway"]}))
    preview = service.create_plan(binding, user, "plan", envelope(
        PlanCreatePayload, {"purpose": "bootstrap", "subject": prepared.subject.model_dump(mode="json")}))
    plan, status = preview["plan"], preview["status"]
    decision = service.approve(binding, plan.ref, second_approver(user), "approve", envelope(ApprovalPayload, {
        "plan_digest": plan.plan_digest, "decision": "approve", "reason_code": "reviewed-metadata",
    }, revision=status.revision, subject=status.ref))
    status = decision["status"]
    return service.apply(binding, plan.ref, user, "apply", envelope(ApplyPayload, {
        "plan_digest": plan.plan_digest, "approval_ref": status.approval_ref,
    }, revision=status.revision, subject=status.ref))


def test_two_applications_register_exact_entries_and_stay_quarantined():
    service, repo, user, composition, _current, bindings = fixture()
    for binding in bindings:
        accepted = approved_operation(service, user, composition, binding)
        completed = OnboardingExecutor(service).run(binding.scope_ref, accepted.ref)
        assert completed.state == "succeeded"
        assert service.summary(binding)["admission"].state == "quarantined"
        assert not service.summary(binding)["ordinary_traffic_verified"]
        entries = repo.list(binding.scope_ref, "platform-service-entry", RegisteredService)
        assert len(entries) == 2
        assert all(row.application_ref == binding.application_ref for row in entries)
        assert all(row.coverage == "platform-catalogue-registration-only" for row in entries)
        effects = service.operation_projection(binding, completed.ref)["effects"]
        assert all(row.state == "verified" for row in effects)
        assert all(row.verification_refs for row in effects)
    # Same shared handle has distinct owned application entries/fences.
    assert repo.get(bindings[0].scope_ref, "platform-service-entry",
                    entry_ref("service:shared-registry"), RegisteredService).application_ref \
        != repo.get(bindings[1].scope_ref, "platform-service-entry",
                    entry_ref("service:shared-registry"), RegisteredService).application_ref


def test_approved_queued_registration_survives_inventory_metadata_refresh():
    service, repo, user, _composition, current, bindings = fixture()
    before = AwsPlatformConfiguration.model_validate(config().model_dump(mode="json"))
    composition = PlatformRegistrationComposition(
        service, before, principal_resolver=lambda _identity: current["user"])
    operation = approved_operation(service, user, composition, bindings[0])
    ownership = AssetOwnership(project="AIGP", layer="application", purpose="validation",
        source_ref="validation:approved", tags={"aigp:project": "AIGP"})
    refreshed = before.model_copy(update={
        "application_ownership": {bindings[0].scope_ref: ownership}})
    PlatformRegistrationComposition(
        service, refreshed, principal_resolver=lambda _identity: current["user"])
    completed = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert completed.state == "succeeded"
    assert len(repo.list(bindings[0].scope_ref, "platform-service-entry", RegisteredService)) == 2
    assert service.summary(bindings[0])["admission"].state == "quarantined"


def test_cross_application_artifact_and_service_reference_are_rejected():
    service, _repo, user, composition, _current, bindings = fixture()
    prepared = composition.prepare(bindings[0], user, "prepare", envelope(
        RegistrationInputPayload, {"service_refs": ["service:shared-registry"]}))
    with pytest.raises(HTTPException) as error:
        service.create_plan(bindings[1], user, "other-plan", envelope(PlanCreatePayload, {
            "purpose": "bootstrap", "subject": prepared.subject.model_dump(mode="json"),
        }))
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        composition.prepare(bindings[0], user, "other-service", envelope(
            RegistrationInputPayload, {"service_refs": ["service:unapproved"]}))
    assert error.value.status_code == 403


def test_current_permission_revocation_prevents_queued_native_write():
    service, repo, user, composition, current, bindings = fixture()
    operation = approved_operation(service, user, composition, bindings[0])
    current["user"] = principal(actions="onboarding:read,registry:read")
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert result.state == "failed"
    assert result.failure_code == "current_authority_denied"
    assert repo.list(bindings[0].scope_ref, "platform-service-entry", RegisteredService) == []


def test_registration_rejects_replacement_and_never_installs_activation():
    service, _repo, user, composition, _current, bindings = fixture()
    assert "activation" not in service.planners
    prepared = composition.prepare(bindings[0], user, "prepare", envelope(
        RegistrationInputPayload, {"service_refs": ["service:shared-registry"]}))
    with pytest.raises(HTTPException) as error:
        service.create_plan(bindings[0], user, "replacement", envelope(PlanCreatePayload, {
            "purpose": "bootstrap", "subject": prepared.subject.model_dump(mode="json"),
            "allow_replacements": True,
        }))
    assert error.value.status_code == 403


def test_prepare_replay_is_original_response_and_changed_content_conflicts():
    service, _repo, user, composition, _current, bindings = fixture()
    body = envelope(RegistrationInputPayload, {"service_refs": ["service:shared-registry"]})
    first = composition.prepare(bindings[0], user, "same", body)
    assert composition.prepare(bindings[0], user, "same", body) == first
    with pytest.raises(HTTPException) as error:
        composition.prepare(bindings[0], user, "same", envelope(
            RegistrationInputPayload, {"service_refs": ["service:gateway"]}))
    assert error.value.status_code == 409


def test_http_registration_profile_does_not_expose_actor_lookup_and_checks_scope():
    service, _repo, _user, _composition, _current, bindings = fixture()
    app = FastAPI()
    register_onboarding_routes(app, service)
    client = TestClient(app)
    prefix = f"/v1/onboarding/applications/{bindings[0].application_ref}/environments/{bindings[0].environment}"
    response = client.get(prefix + "/registration-profile")
    assert response.status_code == 200
    assert "actor_usernames" not in response.text
    response = client.post(prefix + "/registration-inputs", headers={"Idempotency-Key": "http"},
                           json=envelope(RegistrationInputPayload, {
                               "service_refs": ["service:shared-registry"]}).model_dump(mode="json"))
    assert response.status_code == 201
    assert response.json()["coverage"] == "platform-catalogue-registration-only"
    response = client.get(prefix + "/registered-services", headers={
        "x-aigp-actions": "onboarding:read,registry:read", "x-aigp-scopes": bindings[1].scope_ref})
    assert response.status_code == 403


def reference_and_content():
    content = canonical_bytes(config())
    digest = hashlib.sha256(content).hexdigest()
    environ = {
        "AIGP_CONSOLE_MANIFEST_BUCKET": "platform-artifacts",
        "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_BUCKET": "platform-artifacts",
        "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY": f"approved-platform/onboarding/{digest}.json",
        "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_VERSION": "exact-version",
        "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_SHA256": digest,
    }
    return environ, content


@shaped("s3")
class S3:
    def __init__(self, content, *, version="exact-version"):
        self.content, self.version = content, version

    def get_object(self, **kwargs):
        assert kwargs["VersionId"] == "exact-version"
        return {"Body": io.BytesIO(self.content), "VersionId": self.version, "ContentLength": len(self.content)}


def test_exact_pinned_configuration_and_digest_are_required():
    environ, content = reference_and_content()
    loaded = load_configuration(environ=environ, client=S3(content))
    assert loaded.profiles == config().profiles
    assert loaded.actor_usernames == config().actor_usernames
    assert loaded.lambda_runtime_bindings == ()
    with pytest.raises(RuntimeError, match="artifact_metadata"):
        load_configuration(environ=environ, client=S3(content, version="other-version"))
    with pytest.raises(RuntimeError, match="digest_mismatch"):
        load_configuration(environ=environ, client=S3(content + b" "))
    changed = dict(environ, AIGP_CONSOLE_ONBOARDING_CONFIGURATION_VERSION="null")
    with pytest.raises(RuntimeError, match="version_reference"):
        configured_reference(changed)
    changed = dict(environ, AIGP_CONSOLE_ONBOARDING_CONFIGURATION_BUCKET="other")
    with pytest.raises(RuntimeError, match="bucket_mismatch"):
        configured_reference(changed)


def test_the_run_time_pin_is_read_from_its_appconfig_profile_and_fails_closed(monkeypatch):
    """DR24 A1: with the pin profile named, the reference is the AppConfig pin (same checks as the env form)."""
    import json
    from types import SimpleNamespace

    from aigp_console_api.providers.aws import platform_onboarding
    from aigp_console_api.providers.aws.override_reader import (
        STALENESS_BOUND_SECONDS,
        AppConfigDocumentReader,
        ApprovedConfigurationPin,
    )

    environ, _content = reference_and_content()
    pin = {"bucket": "platform-artifacts", "key": environ["AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY"],
           "version": "exact-version", "sha256": environ["AIGP_CONSOLE_ONBOARDING_CONFIGURATION_SHA256"]}
    served = [json.dumps(pin).encode()]

    class AppConfigData:
        down = False

        def start_configuration_session(self, **kwargs):
            assert kwargs["ConfigurationProfileIdentifier"] == "pinprof"
            return {"InitialConfigurationToken": "t"}

        def get_latest_configuration(self, **_kwargs):
            if self.down:
                raise OSError("AppConfig unreachable")
            return {"NextPollConfigurationToken": "t", "Configuration": io.BytesIO(served.pop(0) if served else b"")}

    now = [datetime(2026, 11, 13, tzinfo=UTC)]
    clock = SimpleNamespace(now=lambda: now[0])
    reader = AppConfigDocumentReader(AppConfigData(), ApprovedConfigurationPin, application="gwapp",
                                     environment="pinenv", profile="pinprof", clock=clock)
    monkeypatch.setattr(platform_onboarding, "_pin_reader", lambda *ids: reader)
    pinned = {"AIGP_CONSOLE_MANIFEST_BUCKET": "platform-artifacts",
              **{f"AIGP_CONSOLE_ONBOARDING_CONFIGURATION_{field}": value for field, value in (
                  ("APPLICATION", "gwapp"), ("ENVIRONMENT", "pinenv"), ("PROFILE", "pinprof"))}}
    found = configured_reference(pinned)
    assert (found.bucket, found.key, found.version, found.digest) == tuple(pin.values())
    with pytest.raises(RuntimeError, match="ambiguous_reference"):
        configured_reference({**environ, **pinned})
    with pytest.raises(RuntimeError, match="incomplete_pin"):
        configured_reference({**pinned, "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT": ""})
    reader.client.down = True  # no poll succeeds: past the readers' staleness bound, the pin refuses
    now[0] += timedelta(seconds=STALENESS_BOUND_SECONDS + 1)
    with pytest.raises(RuntimeError, match="pin_unavailable"):
        configured_reference(pinned)


def test_native_current_principal_rechecks_enabled_sub_and_live_group_permissions(monkeypatch):
    issuer, tenant, subject = "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_pool", "tenant:test", "test-sub"
    identity = PrincipalIdentity(
        principal_type=PrincipalType.HUMAN, identity_provider=IdentityProviderKind.COGNITO,
        issuer_id=issuer, provider_tenant_id=tenant, security_domain_id="security-domain:local",
        client_id="approved-client", subject_key=hashlib.sha256(f"{issuer}|{tenant}|{subject}".encode()).hexdigest(),
        roles=("Operator",), expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    configuration = PlatformConfiguration.model_validate({
        **config().model_dump(mode="json"), "actor_usernames": {identity.subject_key: "native-user"}})
    class Cognito:
        enabled = True
        sub = subject
        groups = ["Operator"]

        def admin_get_user(self, **kwargs):
            return {"Username": "native-user", "Enabled": self.enabled, "UserStatus": "CONFIRMED",
                    "UserAttributes": [{"Name": "sub", "Value": self.sub}]}

        def admin_list_groups_for_user(self, **kwargs):
            return {"Groups": [{"GroupName": name} for name in self.groups]}
    import aigp_console_api.providers.aws.platform_onboarding as module
    monkeypatch.setattr(module, "_json_mapping", lambda name: {
        "AIGP_CONSOLE_ROLE_ACTIONS": {"Operator": [ACTION, "onboarding:apply"]},
        "AIGP_CONSOLE_GROUP_SCOPES": {"Operator": ["application-environment:first"]},
        "AIGP_CONSOLE_PROVIDER_TENANT_MAPPINGS": {"cognito:" + tenant: "security-domain:local"},
    }[name])
    monkeypatch.setattr(module, "_policy_authorizer", lambda: None)
    native = Cognito()
    resolver = CognitoCurrentPrincipal(configuration, client=native, environ={
        "AIGP_CONSOLE_JWT_ISSUER": issuer, "AIGP_CONSOLE_JWT_AUDIENCE": "approved-client",
        "AIGP_CONSOLE_ISSUER_TENANT_ID": tenant,
    })
    result = resolver(identity)
    result.require(ACTION, "application-environment:first")
    with pytest.raises(HTTPException):
        result.require(ACTION, "application-environment:second")
    native.groups = []
    with pytest.raises(HTTPException):
        resolver(identity).require(ACTION, "application-environment:first")
    native.enabled = False
    with pytest.raises(HTTPException):
        resolver(identity)
    native.enabled, native.sub = True, "other-sub"
    with pytest.raises(HTTPException):
        resolver(identity)


def test_profile_duplicate_scope_cannot_make_independent_authority_alias():
    values = deepcopy(config().model_dump(mode="json"))
    values["profiles"][1]["allocation_policy"]["scope_ref"] = values["profiles"][0]["allocation_policy"]["scope_ref"]
    with pytest.raises(ValueError, match="unique scopes"):
        PlatformConfiguration.model_validate(values)


def test_ambiguous_same_environment_allocation_never_selects_first_application():
    configuration = config()
    repo = MemoryOnboardingRepository()
    service = OnboardingService(repo, policies=tuple(profile.allocation_policy for profile in configuration.profiles))
    user = principal()
    payload = {
        "organisation_ref": "organisation:platform", "display_name": "New generic application",
        "use_case_ref": "use-case:generic", "owner_ref": "owner:platform",
        "security_domain_ref": "security-domain:local", "data_classification_ref": "classification:synthetic",
        "source_repository_ref": "repository:platform", "environment_refs": ["environment:acceptance"],
    }
    with pytest.raises(HTTPException) as error:
        service.allocate(user, "ambiguous", envelope(AllocationPayload, payload))
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "allocation_policy_ambiguous"
    assert repo.records == {}
    selected = service.allocate(user, "explicit", envelope(AllocationPayload, {
        **payload, "allocation_policy_refs": ["policy:second"],
    }))
    assert selected.application_ref == "application:second"
    assert service.resolve_scope(selected.application_ref, "environment:acceptance", user).scope_ref \
        == "application-environment:second"


def test_selected_policy_cannot_grant_another_domain_or_extra_environment():
    configuration = config()
    service = OnboardingService(MemoryOnboardingRepository(),
                                policies=tuple(profile.allocation_policy for profile in configuration.profiles))
    payload = {
        "organisation_ref": "organisation:platform", "display_name": "Generic",
        "use_case_ref": "use-case:generic", "owner_ref": "owner:platform",
        "security_domain_ref": "security-domain:local", "data_classification_ref": "classification:synthetic",
        "source_repository_ref": "repository:platform", "environment_refs": ["environment:acceptance"],
    }
    with pytest.raises(HTTPException) as error:
        service.allocate(principal(), "foreign", envelope(AllocationPayload, {
            **payload, "allocation_policy_refs": ["policy:foreign"],
        }))
    assert error.value.status_code == 403
    with pytest.raises(HTTPException) as error:
        service.allocate(principal(), "extra", envelope(AllocationPayload, {
            **payload, "allocation_policy_refs": ["policy:first", "policy:second"],
        }))
    assert error.value.status_code == 422


def test_lost_catalogue_write_response_is_reconciled_without_repeating_effect():
    service, repo, user, composition, current, bindings = fixture()
    operation = approved_operation(service, user, composition, bindings[0])
    adapter = composition.adapter
    original_start = adapter.start
    calls = []

    def lost_after_owned_write(context):
        calls.append(context.effect.ref)
        original_start(context)
        raise RuntimeError("simulated-lost-provider-response")

    adapter.start = lost_after_owned_write
    uncertain = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert uncertain.state == "reconciliation_required"
    assert len(calls) == 1
    assert len(repo.list(bindings[0].scope_ref, "platform-service-entry", RegisteredService)) == 1
    # Recovery reads cannot restart the second undispatched write after revocation.
    current["user"] = principal(actions="onboarding:read,registry:read")
    recovered = OnboardingExecutor(service).reconcile(
        bindings[0].scope_ref, operation.ref, expected_revision=uncertain.revision, mode="read_back_only")
    assert recovered.state == "reconciliation_required"
    assert recovered.failure_code == "new_effect_requires_current_approved_resume"
    assert len(calls) == 1


def test_independent_readback_mismatch_prevents_verification():
    service, repo, user, composition, _current, bindings = fixture()
    operation = approved_operation(service, user, composition, bindings[0])
    original_start = composition.adapter.start
    original_get = repo.get

    def start_and_alter_readback(context):
        original_start(context)
        def altered(scope, kind, ref, model):
            row = original_get(scope, kind, ref, model)
            if row is not None and kind == "platform-service-entry":
                return RegisteredService.model_validate({
                    **row.model_dump(mode="json"), "application_ref": "application:foreign",
                })
            return row
        repo.get = altered
        from aigp_console_api.onboarding.executor import Completed
        return Completed()

    composition.adapter.start = start_and_alter_readback
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert result.state == "reconciliation_required"
    assert result.failure_code == "independent_verification_unavailable"


def test_private_config_preparation_is_canonical_non_overwriting_and_no_provider_call(tmp_path):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "infra" / "tools" / "platform_config.py"
    specification = importlib.util.spec_from_file_location("platform_config_tool", path)
    tool = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(tool)
    source = tmp_path / "source.json"
    source.write_bytes(canonical_bytes({
        **config().model_dump(mode="json"), "actor_usernames": {"approved-key": "private-native-username"}}))
    output = tmp_path / "prepared"
    receipt = tool.prepare(source=source, output=output, bucket="private-manifest-bucket")
    native = (output / "onboarding-configuration.json").read_bytes()
    assert hashlib.sha256(native).hexdigest() == receipt["sha256"]
    assert receipt["version_id"] is None
    assert "private-native-username" not in (output / "preparation.json").read_text()
    assert (output.stat().st_mode & 0o777) == 0o700
    assert ((output / "onboarding-configuration.json").stat().st_mode & 0o777) == 0o600
    with pytest.raises(FileExistsError):
        tool.prepare(source=source, output=output, bucket="private-manifest-bucket")


@pytest.mark.parametrize("revoke", [False, True])
def test_portable_attested_workload_authority_is_scoped_distinct_from_human_approval(revoke):
    """Controlled attestation port only; default Cognito HTTP remains human-only."""
    service, repo, human, composition, _current, bindings = fixture()
    identity = PrincipalIdentity(
        principal_type=PrincipalType.SERVICE, identity_provider=IdentityProviderKind.AWS_IAM,
        subject_key="controlled-attested-workload", issuer_id="aws:controlled-account:controlled-region",
        security_domain_id="security-domain:local", auth_method="workload",
    )
    machine = ConsolePrincipal(
        identity=identity, actions=frozenset({"onboarding:apply", ACTION}),
        scope_refs=frozenset({bindings[0].scope_ref}),
    )
    current = {"principal": machine}
    # Trusted configuration port supplies independently current attested identity;
    # no browser/request field supplies this callback or these grants.
    service.authority.principal_resolver = lambda supplied: current["principal"]
    prepared = composition.prepare(bindings[0], human, "prepare-machine", envelope(
        RegistrationInputPayload, {"service_refs": ["service:shared-registry"]}))
    preview = service.create_plan(bindings[0], human, "plan-machine", envelope(
        PlanCreatePayload, {"purpose": "bootstrap", "subject": prepared.subject.model_dump(mode="json")}))
    status, plan = preview["status"], preview["plan"]
    approved = service.approve(bindings[0], plan.ref, second_approver(human), "approve-machine", envelope(ApprovalPayload, {
        "plan_digest": plan.plan_digest, "decision": "approve", "reason_code": "independent-human-approval",
    }, revision=status.revision, subject=status.ref))
    status = approved["status"]
    accepted = service.apply(bindings[0], plan.ref, machine, "machine-apply", envelope(ApplyPayload, {
        "plan_digest": plan.plan_digest, "approval_ref": status.approval_ref,
    }, revision=status.revision, subject=status.ref))
    assert accepted.requested_by_ref == "principal:aws_iam:controlled-attested-workload"
    if revoke:
        current["principal"] = ConsolePrincipal(identity=identity, actions=frozenset(),
                                                scope_refs=frozenset({bindings[0].scope_ref}))
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, accepted.ref)
    assert result.state == ("failed" if revoke else "succeeded")
    rows = repo.list(bindings[0].scope_ref, "platform-service-entry", RegisteredService)
    assert len(rows) == (0 if revoke else 1)
    with pytest.raises(HTTPException):
        machine.require("onboarding:apply", bindings[1].scope_ref)
    with pytest.raises(HTTPException):
        machine.require("onboarding:approve", bindings[0].scope_ref)


def test_default_native_cognito_adapter_does_not_accept_browser_claimed_workload():
    configuration = config()
    identity = PrincipalIdentity(
        principal_type=PrincipalType.SERVICE, identity_provider=IdentityProviderKind.COGNITO,
        subject_key="a-machine-client-is-not-a-user-group", issuer_id="https://cognito-idp.us-east-1.amazonaws.com/pool",
        client_id="machine-client", provider_tenant_id="tenant", security_domain_id="security-domain:local",
    )
    class NoNativeCalls:
        def __getattr__(self, _name):
            raise AssertionError("Unsupported workload must be denied before native user/group lookup")
    resolver = CognitoCurrentPrincipal(configuration, client=NoNativeCalls(), environ={
        "AIGP_CONSOLE_JWT_ISSUER": identity.issuer_id, "AIGP_CONSOLE_JWT_AUDIENCE": "machine-client",
        "AIGP_CONSOLE_ISSUER_TENANT_ID": "tenant",
    })
    with pytest.raises(HTTPException):
        resolver(identity)


def test_workspace_metadata_is_scoped_public_projection_without_organisation_or_source_grant():
    service, repo, _user, _composition, _current, bindings = fixture()
    binding = bindings[0]
    metadata = binding.workspace_metadata
    assert set(metadata.model_dump()) == {
        "application_ref", "environment", "scope_ref", "display_name", "use_case_ref", "owner_ref",
    }
    assert metadata.application_ref == binding.application_ref
    assert metadata.environment == binding.environment
    assert metadata.scope_ref == binding.scope_ref
    assert metadata.display_name == "application:first"
    # Exact composite readers can read public labels without the organisation
    # directory; no global Query/Scan or fallback to private source records.
    original_get = repo.get
    seen = []
    def get(scope, kind, ref, model):
        seen.append((scope, kind))
        assert scope != "organisation:platform"
        return original_get(scope, kind, ref, model)
    repo.get = get
    app = FastAPI()
    register_onboarding_routes(app, service)
    client = TestClient(app)
    path = f"/v1/onboarding/applications/{binding.application_ref}/environments/{binding.environment}/workspace-metadata"
    response = client.get(path, headers={
        "x-aigp-actions": "onboarding:read", "x-aigp-scopes": binding.scope_ref,
    })
    assert response.status_code == 200
    assert response.json() == metadata.model_dump(mode="json")
    assert all(kind != "application" for _scope, kind in seen)
    assert "source_repository" not in response.text
    assert "organisation" not in response.text
    denied = client.get(path, headers={
        "x-aigp-actions": "onboarding:read", "x-aigp-scopes": bindings[1].scope_ref,
    })
    assert denied.status_code == 403


def test_inherited_refresh_preserves_public_metadata_and_labels_do_not_grant_authority():
    service, _repo, user, _composition, _current, bindings = fixture()
    binding = bindings[0]
    original = binding.workspace_metadata
    refreshed = service.replace_binding_intent(
        binding, actor_ref="service:platform-baseline-owner",
        changes={"platform_baseline_version": binding.platform_baseline_version + 1},
    )
    assert refreshed.workspace_metadata == original
    assert refreshed.desired_generation == binding.desired_generation + 1
    with pytest.raises(HTTPException):
        service.replace_binding_intent(
            refreshed, actor_ref="service:platform-baseline-owner",
            changes={"workspace_metadata": {**original.model_dump(mode="json"), "display_name": "Administrator"}},
        )
    # Informational owner/use-case/display labels cannot confer the other scope.
    metadata_reader = principal(actions="onboarding:read", scopes=binding.scope_ref, subject=original.owner_ref)
    with pytest.raises(HTTPException):
        metadata_reader.require("onboarding:approve", binding.scope_ref)
    with pytest.raises(HTTPException):
        service.resolve_scope(bindings[1].application_ref, bindings[1].environment, metadata_reader)


def test_workspace_metadata_rejects_cross_application_environment_and_extra_private_fields():
    service, _repo, _user, _composition, _current, bindings = fixture()
    original = bindings[0].workspace_metadata.model_dump(mode="json")
    for field, value in (("application_ref", bindings[1].application_ref),
                         ("environment", "environment:foreign"), ("scope_ref", bindings[1].scope_ref)):
        with pytest.raises(ValueError, match="another application"):
            type(bindings[0]).model_validate({
                **bindings[0].model_dump(mode="json"), "workspace_metadata": {**original, field: value},
            })
    with pytest.raises(ValueError):
        ApplicationWorkspaceMetadata.model_validate({**original, "source_repository_ref": "repository:private"})


def test_thirty_two_environment_allocations_publish_metadata_within_atomic_transaction_limit():
    configuration = config()
    original = configuration.profiles[0].allocation_policy
    policies = tuple(original.model_copy(update={
        "policy_ref": f"policy:multi-{index:02d}", "environment": f"environment:multi-{index:02d}",
        "scope_ref": f"application-environment:multi-{index:02d}",
    }) for index in range(32))
    repo = MemoryOnboardingRepository()
    service = OnboardingService(repo, policies=policies)
    sizes, transaction = [], repo.transaction
    def capture(writes):
        sizes.append(len(writes))
        return transaction(writes)
    repo.transaction = capture
    user = principal()
    allocated = service.allocate(user, "all-environments", envelope(AllocationPayload, {
        "organisation_ref": original.organisation_ref, "display_name": "Readable platform application",
        "use_case_ref": "use-case:generic-public", "owner_ref": "owner:platform",
        "security_domain_ref": original.security_domain_ref, "data_classification_ref": "classification:synthetic",
        "source_repository_ref": "repository:platform", "environment_refs": [policy.environment for policy in policies],
    }))
    assert sizes == [98]
    for policy in policies:
        value = service.resolve_scope(allocated.application_ref, policy.environment, user)
        assert value.workspace_metadata.display_name == "Readable platform application"
        assert value.workspace_metadata.environment == policy.environment
        assert value.workspace_metadata.scope_ref == policy.scope_ref
