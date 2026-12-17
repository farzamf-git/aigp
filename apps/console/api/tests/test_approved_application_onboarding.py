"""Installed-host integration gates; controlled AWS clients, real local signatures."""
from __future__ import annotations

import base64
import hashlib
import importlib.metadata
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, utils
from fastapi import HTTPException

from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.test_onboarding_contract_config import (
    compilation_fixture,
    source_manifest_fixture,
)
from apps.console.api.tests.test_onboarding_lifecycle import second_approver
from apps.console.api.tests.test_platform_registration import config, envelope, fixture, principal
from aigp_console_api.onboarding.adopter_manifest import (
    ApplicationSchemaManifest,
    SourceInventoryImportPayload,
)
from aigp_console_api.onboarding.attestations import dsse_pae
from aigp_console_api.onboarding.configuration_models import (
    ConfigurationCompilePayload,
    ConfigurationDraftValues,
)
from aigp_console_api.onboarding.contract_config_routes import ParentProfileProjection
from aigp_console_api.onboarding.executor import OnboardingExecutor
from aigp_console_api.onboarding.platform import (
    PlatformRegistrationComposition,
    registration_configuration_digest,
)
from aigp_console_api.onboarding.service import header
from aigp_console_api.onboarding_contracts import (
    ApplyPayload,
    ApprovalPayload,
    BootstrapInputBundleRef,
    EffectiveBindingSnapshot,
    PlanCreatePayload,
    canonical_bytes,
    content_digest,
)
from aigp_console_api.providers.aws.application_onboarding import ApprovedApplicationComposition
from aigp_console_api.providers.aws.approved_adapters import (
    ApprovedApplicationAdapter,
    ApprovedInstallation,
    installed_tree,
    load_approved_factory,
)
from aigp_console_api.providers.aws.platform_onboarding import AwsPlatformConfiguration

DIGEST = "sha256:" + "1" * 64
KEY_ARN = "arn:aws:kms:us-west-2:123456789012:key/12345678-1234-1234-1234-123456789abc"


@shaped("kms")
class LocalSigningKms:
    """KMS-shaped controlled client performing actual ECDSA verification."""
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.enabled = True
        self.requests = []

    def describe_key(self, **args):
        assert args == {"KeyId": KEY_ARN}
        return {"KeyMetadata": {"Arn": KEY_ARN, "KeyState": "Enabled" if self.enabled else "Disabled",
                                "KeyUsage": "SIGN_VERIFY", "SigningAlgorithms": ["ECDSA_SHA_256"]}}

    def verify(self, **args):
        assert args["KeyId"] == KEY_ARN and args["MessageType"] == "DIGEST"
        self.requests.append(args)
        self.key.public_key().verify(args["Signature"], args["Message"], ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        return {"SignatureValid": True, "KeyId": KEY_ARN, "SigningAlgorithm": "ECDSA_SHA_256"}


def store(repository, scope, value, schema="schema:approved-source"):
    data = value if isinstance(value, bytes) else canonical_bytes(value)
    # Source/template bytes can be non-JSON and require an exact descriptor.
    from aigp_console_api.onboarding_contracts import ArtifactRef
    descriptor = ArtifactRef(artifact_ref="artifact:" + hashlib.sha256(data).hexdigest(),
        digest="sha256:" + hashlib.sha256(data).hexdigest(), media_type="application/json",
        size_bytes=len(data), schema_ref=schema, publisher_ref="publisher:approved-ci")
    repository.put_artifact(scope, descriptor, data)
    return descriptor


def signed_source(repository, profile, kms, *, omitted_owner_mappings=()):
    policy = profile.allocation_policy
    inputs = compilation_fixture()
    value = source_manifest_fixture().model_dump(mode="json")
    source = store(repository, policy.scope_ref, b"approved-source-archive")
    template = store(repository, policy.scope_ref, b"# approved source consumer wiring\n")
    source_map = store(repository, policy.scope_ref, {"consumer": "consumer:approved"})
    value.update(application_ref=policy.application_ref, environment=policy.environment,
                 scope_ref=policy.scope_ref, manifest_ref="manifest:" + policy.application_ref,
                 sdk_release_ref=profile.sdk_release_ref, source_binding={
                     "repository_ref": policy.permitted_repository_refs[0], "revision": profile.source_revision,
                     "source_artifact": source.model_dump(mode="json"), "source_policy_ref": policy.source_policy_ref,
                     "sdk_release_ref": profile.sdk_release_ref},
                 wiring_template=template.model_dump(mode="json"), source_map=source_map.model_dump(mode="json"),
                 installed_package_digests={"example-consumer": DIGEST},
                 owner_mappings=[{"owner": owner, "owner_schema_ref": inputs.schema_refs[owner],
                     "application_pointer": inputs.owner_settings_pointers.get(owner),
                     "consumer_ref": "consumer:" + owner, "validator_ref": "validator:tool", "effect": "restart"}
                     for owner in inputs.parent_values if owner not in omitted_owner_mappings])
    manifest = ApplicationSchemaManifest.model_validate(value)
    manifest_artifact = store(repository, policy.scope_ref, manifest)
    statement = {"_type": "https://in-toto.io/Statement/v1", "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [{"name": "application-schema.json", "digest": {"sha256": manifest_artifact.digest[7:]}}],
        "predicate": {"buildDefinition": {"buildType": "https://example.invalid/approved-export/v1",
            "externalParameters": {"revision": profile.source_revision}, "resolvedDependencies": [{
                "uri": "https://example.invalid/approved.git", "digest": {"gitCommit": profile.source_revision}}]},
            "runDetails": {"builder": {"id": "builder:approved"}}}}
    payload = canonical_bytes(statement)
    signature = kms.key.sign(dsse_pae("application/vnd.in-toto+json", payload), ec.ECDSA(hashes.SHA256()))
    signed = store(repository, policy.scope_ref, {"payloadType": "application/vnd.in-toto+json",
        "payload": base64.b64encode(payload).decode(), "signatures": [{
            "keyid": KEY_ARN, "sig": base64.b64encode(signature).decode()}]})
    source_inventory_ref = "source-inventory:" + content_digest({"scope": policy.scope_ref,
        "manifest_ref": manifest.manifest_ref, "inventory_revision": manifest.inventory_revision})[7:]
    approved_config = {"target": "target:" + policy.application_ref, "scope": policy.scope_ref,
                       "application_settings": inputs.application_settings,
                       "runtime_bindings": inputs.runtime_bindings, "ci_requirements": inputs.ci_requirements}
    approved = ApprovedApplicationAdapter(
        adapter_ref="approved-adapter:" + policy.application_ref, application_ref=policy.application_ref,
        environment=policy.environment, scope_ref=policy.scope_ref, target_binding_ref=approved_config["target"],
        account_id="123456789012", region="us-west-2", installation=ApprovedInstallation(
            distribution="example-consumer", version="1", factory="example_consumer.adapter:create_adapter",
            tree_digest=DIGEST, package_artifact_digest=DIGEST),
        source=dict(artifact_name="application-schema.json", signers=[dict(key_arn=KEY_ARN,
            signer_ref="signer:approved", builder_ref="builder:approved", signing_algorithm="ECDSA_SHA_256")],
            build_type="https://example.invalid/approved-export/v1", external_parameters={"revision": profile.source_revision},
            repository_uri="https://example.invalid/approved.git", source_subject_ref=manifest.source_subject_ref,
            source_inventory_ref=source_inventory_ref, schema_manifest=manifest_artifact, source_model_attestation=signed),
        allowed_actions=("gateway:verify",), allowed_owners=("gateway",),
        allowed_purposes=("bootstrap", "activation"), allowed_target_identities=(approved_config["target"],),
        configuration=approved_config, configuration_digest=content_digest(approved_config),
        parent_profiles=tuple(ParentProfileProjection(ref="parent:" + owner, label=owner, revision=1,
            digest=content_digest(values), owner=owner, schema_ref=inputs.schema_refs[owner], values=values)
            for owner, values in inputs.parent_values.items()), rule_sets=tuple(inputs.rule_sets.values()),
        parent_read_set_refs=inputs.read_set_refs)
    return approved, manifest


class ControlledFactory:
    def __init__(self):
        self.starts, self.reads, self.settings = [], [], []
        self.uncertain, self.proof = False, "passed"

    def __call__(self, approved):
        def settings(values):
            self.settings.append((approved["scope"], deepcopy(values)))
            if values.get("application_owned", {}).get("mode") != "sample":
                raise ValueError("Actual application invariant rejected")
            return values
        def scope(context):
            assert context["binding"]["scope_ref"] == approved["scope"]
            assert context["effect"]["target_binding_ref"] == approved["target"]
        def start(context):
            scope(context)
            assert context["payload"] == {"target": approved["target"], "scope": approved["scope"]}
            self.starts.append(approved["scope"])
            return {"state": "uncertain" if self.uncertain else "completed", "reason_code": "ordinary-request-issued"}
        def read_back(context):
            scope(context)
            self.reads.append(approved["scope"])
            now = datetime.now(UTC)
            return [dict(subject_ref=approved["target"], subject_digest=context["effect"]["desired_postcondition_digest"],
                check_id="ordinary-request", check_version="1", source="controlled-native-ordinary-request",
                outcome=self.proof, observed_at=now.isoformat(), expires_at=(now + timedelta(seconds=120)).isoformat(),
                coverage="Actual local provider-port ordinary request read-back", evidence={
                    "request_ref": "request:" + approved["scope"], "billing_class": "application-usage"})]
        def planner(context):
            descriptor = context["put_artifact"]({"target": approved["target"], "scope": approved["scope"]},
                                                  "schema:approved-payload")
            return dict(read_set=[], effects=[dict(effect_id="ordinary-acceptance", owner="gateway",
                adapter_ref="adapter:approved-ordinary", adapter_version="1", action="gateway:verify",
                target_binding_ref=approved["target"], payload=dict(kind="approved-native",
                    owner_schema_ref="schema:gateway", owner_schema_version="1", input_artifact=descriptor),
                precondition=dict(ownership_receipt_ref="ownership:" + approved["scope"],
                    required_grant_actions=["gateway:verify"], target_epoch=context["current_target_epoch"](approved["target"]),
                    conflict_policy_ref="conflict:approved"), desired_postcondition_digest=content_digest(approved))],
                verification_requirements=[dict(check_id="ordinary-request", check_version="1", owner="gateway",
                    subject_binding_ref=approved["target"], subject_digest=content_digest(approved), required=True,
                    freshness_policy_ref="freshness:ordinary", evidence_schema_ref="schema:native-acceptance-evidence@v1",
                    verification_adapter_ref="adapter:approved-ordinary")],
                compensation_policy=dict(mode="separately_approved", expected_postcondition_rule_ref="rule:postimage"))
        return dict(settings_validator=settings, authoring_choices=lambda _: {"required_inputs": ["application-owned settings"]},
            planners={"bootstrap": planner, "activation": planner}, effects={"approved-native": dict(
                owner="gateway", adapter_ref="adapter:approved-ordinary", adapter_version="1",
                actions=["gateway:verify"], purposes=["bootstrap", "activation"], destructive=False, replacement=False,
                payload_schema={"type": "object", "properties": {"target": {"type": "string"}, "scope": {"type": "string"}},
                                "required": ["target", "scope"], "additionalProperties": False},
                start=start, poll=lambda *_: {"state": "completed", "reason_code": "read-current"},
                reconcile=lambda _: {"state": "completed", "reason_code": "read-current"},
                read_back=read_back, ownership_validator=scope,
                target_identity_resolver=lambda context: (scope(context), approved["target"])[1])})


def native_fixture(import_source=True, *, omitted_owner_mappings=()):
    service, repository, user, _, current, bindings = fixture()
    kms, factory = LocalSigningKms(), ControlledFactory()
    sources = tuple(signed_source(repository, profile, kms, omitted_owner_mappings=omitted_owner_mappings)
                    for profile in config().profiles)
    configuration = AwsPlatformConfiguration(profiles=config().profiles,
        application_adapters=tuple(pair[0] for pair in sources))
    PlatformRegistrationComposition(service, configuration, principal_resolver=lambda _: current["user"])
    composition = ApprovedApplicationComposition(service, configuration, loader=lambda _: factory,
                                               kms_clients={KEY_ARN: kms})
    if import_source:
        for binding, (approved, _manifest) in zip(bindings, sources, strict=True):
            composition.service.contract_configuration_service.import_source_inventory(binding, user, "source-import", envelope(
                SourceInventoryImportPayload, dict(schema_manifest=approved.source.schema_manifest,
                    source_model_attestation=approved.source.source_model_attestation)))
    return service, repository, user, composition, current, bindings, factory, kms, sources


def planned_operation(service, repository, user, composition, binding, sources, purpose="bootstrap"):
    approved, manifest = sources
    if purpose == "bootstrap":
        subject = BootstrapInputBundleRef(kind="bootstrap-input-bundle", input_artifact=approved.source.schema_manifest,
            approved_source_binding=manifest.source_binding, quarantine_policy_ref="quarantine:approved")
    else:
        snapshot = EffectiveBindingSnapshot(**header("snapshot:" + binding.scope_ref, binding.scope_ref, "actor:approved"),
            draft_ref="draft:approved", draft_revision=1, source_revision=manifest.source_binding.revision,
            sdk_release_ref=manifest.sdk_release_ref, compiler_version="approved:1",
            canonical_artifact=approved.source.schema_manifest, system_digest=DIGEST, effective_control_digest=DIGEST,
            configuration_digest=DIGEST, contract_manifest_digest=DIGEST, reference_digest=DIGEST,
            parent_provenance=(), resolved_bindings=(), secret_reference_policy_ref="secrets:references-only",
            read_set=(), snapshot_digest=DIGEST)
        repository.insert(binding.scope_ref, "snapshot", snapshot.ref, snapshot)
        subject = {"kind": "effective-binding-snapshot", "snapshot_ref": snapshot.ref, "snapshot_digest": snapshot.snapshot_digest}
    projection = service.create_plan(binding, user, "native-plan", envelope(PlanCreatePayload, dict(purpose=purpose, subject=subject)))
    projection = service.approve(binding, projection["plan"].ref, second_approver(user), "native-approve", envelope(ApprovalPayload,
        dict(plan_digest=projection["plan"].plan_digest, decision="approve", reason_code="reviewed-native"),
        revision=projection["status"].revision, subject=projection["status"].ref))
    return service.apply(binding, projection["plan"].ref, user, "native-apply", envelope(ApplyPayload,
        dict(plan_digest=projection["plan"].plan_digest, approval_ref=projection["status"].approval_ref),
        revision=projection["status"].revision, subject=projection["status"].ref))


def test_two_approved_applications_share_kind_without_scope_or_payload_leak():
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture()
    for binding, source in zip(bindings, sources, strict=True):
        operation = planned_operation(service, repo, user, composition, binding, source)
        result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
        assert result.state == "succeeded"
        assert service.summary(binding)["admission"].state == "quarantined"
    assert factory.starts == [binding.scope_ref for binding in bindings]
    assert factory.reads == factory.starts
    registration = service.adapters["approved-native"]
    effect = service.repository.list(bindings[0].scope_ref, "plan", __import__(
        "aigp_console_api.onboarding_contracts", fromlist=["OnboardingPlan"]).OnboardingPlan)[0].effects[0]
    with pytest.raises(AssertionError):
        registration.validate_effect(effect, bindings[1])


def test_actual_native_activation_requires_ordinary_readback_before_admission():
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture()
    operation = planned_operation(service, repo, user, composition, bindings[0], sources[0], "activation")
    assert service.summary(bindings[0])["ordinary_traffic_verified"] is False
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert result.state == "succeeded" and factory.reads == [bindings[0].scope_ref]
    assert service.summary(bindings[0])["ordinary_traffic_verified"] is True


@pytest.mark.parametrize("proof", ["failed", "unavailable"])
def test_cloud_success_without_independent_application_proof_never_activates(proof):
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture()
    factory.proof = proof
    operation = planned_operation(service, repo, user, composition, bindings[0], sources[0], "activation")
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert result.state == "reconciliation_required" and not service.summary(bindings[0])["ordinary_traffic_verified"]


def test_uncertain_request_is_recovered_without_replaying_paid_mutation_after_human_revocation():
    service, repo, user, composition, current, bindings, factory, _, sources = native_fixture()
    factory.uncertain = True
    operation = planned_operation(service, repo, user, composition, bindings[0], sources[0], "activation")
    executor = OnboardingExecutor(service)
    uncertain = executor.run(bindings[0].scope_ref, operation.ref)
    assert uncertain.state == "reconciliation_required" and len(factory.starts) == 1
    current["user"] = principal(actions="onboarding:read")
    recovered = executor.reconcile(bindings[0].scope_ref, operation.ref, expected_revision=uncertain.revision)
    assert recovered.state == "succeeded" and len(factory.starts) == 1
    assert service.summary(bindings[0])["ordinary_traffic_verified"]


def test_revoked_human_mutation_grant_does_not_dispatch_native_request():
    service, repo, user, composition, current, bindings, factory, _, sources = native_fixture()
    operation = planned_operation(service, repo, user, composition, bindings[0], sources[0], "activation")
    current["user"] = principal(actions="onboarding:read")
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert result.state != "succeeded" and not factory.starts


def test_missing_imported_adapter_source_is_fail_closed_before_plan():
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture(False)
    with pytest.raises(HTTPException, match="signed source inventory"):
        planned_operation(service, repo, user, composition, bindings[0], sources[0])
    assert not factory.starts


def test_kms_disabled_or_source_signature_tamper_is_denied_before_manifest_import():
    service, _, user, composition, _, bindings, _, kms, sources = native_fixture(False)
    approved = sources[0][0]
    kms.enabled = False
    with pytest.raises(ValueError, match="trusted signer"):
        service.contract_configuration_service.import_source_inventory(bindings[0], user, "disabled", envelope(
            SourceInventoryImportPayload, dict(schema_manifest=approved.source.schema_manifest,
                source_model_attestation=approved.source.source_model_attestation)))
    assert composition.entries[bindings[0].scope_ref]["approved"] == approved


def test_current_native_configuration_is_bound_to_receipt_and_queued_effect():
    service, repo, user, composition, _, bindings, factory, _, sources = native_fixture()
    operation = planned_operation(service, repo, user, composition, bindings[0], sources[0])
    before = composition.configuration
    changed = before.model_dump(mode="json")
    changed["application_adapters"][0]["configuration"]["ci_requirements"] = {"gates": ["gate:changed"]}
    changed["application_adapters"][0]["configuration_digest"] = content_digest(changed["application_adapters"][0]["configuration"])
    after = AwsPlatformConfiguration.model_validate(changed)
    assert registration_configuration_digest(before) != registration_configuration_digest(after)
    composition.entries[bindings[0].scope_ref]["approved"] = after.application_adapters[0]
    with pytest.raises(HTTPException) as conflict:
        OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert conflict.value.status_code == 409 and not factory.starts
    approved, manifest = sources[0]
    fresh = composition.planner("bootstrap")(PlanCreatePayload(purpose="bootstrap", subject=BootstrapInputBundleRef(
        kind="bootstrap-input-bundle", input_artifact=approved.source.schema_manifest,
        approved_source_binding=manifest.source_binding, quarantine_policy_ref="quarantine:approved")), bindings[0], user)
    assert fresh.read_set[-1].digest == content_digest(after.application_adapters[0])


def test_actual_signed_source_authoring_and_full_application_validator_compile():
    service, repo, user, composition, _, bindings, factory, _, _ = native_fixture()
    domain, binding = service.contract_configuration_service, bindings[0]
    choices = domain.authoring_choices(binding, user)
    assert len(choices.installed_owner_schemas) == 29 and choices.required_inputs == ("application-owned settings",)
    inputs = compilation_fixture()
    values = inputs.draft.values.model_copy(update={"target_binding_ref": composition.entries[binding.scope_ref]["approved"].target_binding_ref})
    draft = domain.save_draft(binding, user, "native-config", envelope(ConfigurationDraftValues, values), kind="configuration_draft")
    result = domain.compile(binding, user, "native-compile", envelope(ConfigurationCompilePayload, dict(
        source_subject_ref="source:app", target_binding_ref=values.target_binding_ref,
        parent_read_set_refs=inputs.read_set_refs), revision=draft.revision, subject=draft.ref))
    assert result.status == "ready_for_certification" and not result.blockers
    assert result.artifact_manifest and result.configuration_digest
    assert factory.settings and all(scope == binding.scope_ref for scope, _ in factory.settings)
    assert all(repo.get_artifact(binding.scope_ref, inventory.artifact) for inventory in repo.list(
        binding.scope_ref, "artifact", __import__("aigp_console_api.onboarding_contracts", fromlist=["ArtifactInventory"]).ArtifactInventory))
    with pytest.raises(HTTPException):
        domain.compile(bindings[1], user, "cross-scope-compile", envelope(ConfigurationCompilePayload,
            dict(source_subject_ref="source:app", target_binding_ref=values.target_binding_ref,
                 parent_read_set_refs=inputs.read_set_refs), revision=draft.revision, subject=draft.ref))


@pytest.mark.parametrize("factory,distribution", [("sys:create_adapter", "example-consumer"),
    ("aigp_console_api.main:create_app", "example-consumer"), ("example_consumer:create_adapter", "boto3")])
def test_reserved_runtime_platform_or_provider_imports_never_become_consumer_adapters(factory, distribution):
    with pytest.raises(ValueError):
        ApprovedInstallation(distribution=distribution, version="1", tree_digest=DIGEST,
                             package_artifact_digest=DIGEST, factory=factory)


def test_distribution_owned_import_is_verified_before_execution_and_loaded_origin_pinned(tmp_path, monkeypatch):
    name = "isolated_approved_adapter"
    package = tmp_path / name
    package.mkdir()
    (package / "__init__.py").write_text("")
    module = package / "adapter.py"
    module.write_text("def create_adapter(config):\n    return {'approved': config}\n")
    dist = SimpleNamespace(version="1", files=[Path(name + "/__init__.py"), Path(name + "/adapter.py")],
                           locate_file=lambda path: tmp_path / path)
    monkeypatch.setattr(importlib.metadata, "distribution", lambda _: dist)
    monkeypatch.syspath_prepend(str(tmp_path))
    _dist, digest, _owned = installed_tree("example-consumer")
    pin = ApprovedInstallation(distribution="example-consumer", version="1", tree_digest=digest,
                               package_artifact_digest=DIGEST, factory=name + ".adapter:create_adapter")
    try:
        assert load_approved_factory(pin)({"id": "approved"}) == {"approved": {"id": "approved"}}
        assert load_approved_factory(pin) is load_approved_factory(pin)
        module.write_text("raise AssertionError('unreviewed module executed')\n")
        with pytest.raises(RuntimeError, match="pinned release"):
            load_approved_factory(pin)
    finally:
        sys.modules.pop(name + ".adapter", None)
        sys.modules.pop(name, None)


def test_unverified_already_loaded_module_is_rejected_even_with_matching_origin(tmp_path, monkeypatch):
    name = "already_loaded_unapproved_adapter"
    module = tmp_path / (name + ".py")
    module.write_text("def create_adapter(config):\n    return config\n")
    dist = SimpleNamespace(version="1", files=[Path(module.name)], locate_file=lambda path: tmp_path / path)
    monkeypatch.setattr(importlib.metadata, "distribution", lambda _: dist)
    monkeypatch.syspath_prepend(str(tmp_path))
    _dist, digest, _owned = installed_tree("example-consumer")
    pin = ApprovedInstallation(distribution="example-consumer", version="1", tree_digest=digest,
                               package_artifact_digest=DIGEST, factory=name + ":create_adapter")
    monkeypatch.setitem(sys.modules, name, SimpleNamespace(__file__=str(module)))
    with pytest.raises(RuntimeError, match="already imported"):
        load_approved_factory(pin)


def test_source_signer_revoked_between_approval_and_dispatch_prevents_mutation():
    service, repo, user, composition, _, bindings, factory, kms, sources = native_fixture()
    operation = planned_operation(service, repo, user, composition, bindings[0], sources[0])
    kms.enabled = False
    result = OnboardingExecutor(service).run(bindings[0].scope_ref, operation.ref)
    assert result.state != "succeeded" and not factory.starts


def test_modified_manifest_bytes_or_signature_cannot_be_imported_as_approved_source():
    service, repo, user, composition, _, bindings, _, _, sources = native_fixture(False)
    approved = sources[0][0]
    data = repo.get_artifact(bindings[0].scope_ref, approved.source.schema_manifest) + b" "
    different = store(repo, bindings[0].scope_ref, data)
    with pytest.raises(HTTPException) as pinned:
        service.contract_configuration_service.import_source_inventory(bindings[0], user, "tamper-pin", envelope(
            SourceInventoryImportPayload, dict(schema_manifest=different,
                source_model_attestation=approved.source.source_model_attestation)))
    assert pinned.value.status_code == 409
    # Even a separately reviewed artifact reference cannot rescue a statement
    # whose authenticated subject digest names different exact manifest bytes.
    altered = approved.model_copy(update={"source": approved.source.model_copy(update={"schema_manifest": different})})
    composition.entries[bindings[0].scope_ref]["approved"] = altered
    with pytest.raises(ValueError, match="exact manifest bytes"):
        service.contract_configuration_service.import_source_inventory(bindings[0], user, "tamper-signature", envelope(
            SourceInventoryImportPayload, dict(schema_manifest=different,
                source_model_attestation=approved.source.source_model_attestation)))


def test_missing_native_action_in_reviewed_preconditions_is_rejected():
    service, _, user, composition, _, bindings, _, _, sources = native_fixture()
    approved, manifest = sources[0]
    preview = composition.planner("bootstrap")(PlanCreatePayload(purpose="bootstrap", subject=BootstrapInputBundleRef(
        kind="bootstrap-input-bundle", input_artifact=approved.source.schema_manifest,
        approved_source_binding=manifest.source_binding, quarantine_policy_ref="quarantine:approved")), bindings[0], user)
    effect = preview.effects[0]
    weakened = effect.model_copy(update={"precondition": effect.precondition.model_copy(
        update={"required_grant_actions": ("onboarding:read",)})})
    with pytest.raises(HTTPException):
        composition.check_native_effect(weakened, bindings[0], "bootstrap")


def test_projection_authority_participates_in_receipt_digest_but_empty_defaults_do_not():
    from aigp_console_api.providers.aws.consumer_projection import ConsumerProjectionBinding
    before = AwsPlatformConfiguration(profiles=config().profiles)
    feed = ConsumerProjectionBinding(binding_ref="feed:first", application_ref="application:first",
        environment="environment:acceptance", scope_ref="application-environment:first",
        table_arn="arn:aws:dynamodb:us-west-2:123456789012:table/approved-feed", partition_value="OBS#first#acceptance",
        resource_refs=("resource:first",), permitted_sources=("ledger:approved",))
    after = AwsPlatformConfiguration(profiles=config().profiles, consumer_projection_bindings=(feed,))
    assert registration_configuration_digest(before) != registration_configuration_digest(after)
    tampered = after.model_copy(update={"consumer_projection_bindings": (
        feed.model_copy(update={"partition_value": "OBS#other#acceptance"}),)})
    assert registration_configuration_digest(after) != registration_configuration_digest(tampered)
    legacy = before.model_dump(mode="json", exclude={"resource_inventory", "application_ownership", "application_adapters", "consumer_projection_bindings", "shared_gateway", "consumer_observation_retention_seconds"})
    assert registration_configuration_digest(before) == content_digest(legacy)


@pytest.mark.parametrize("values", [
    {"actions": ["dynamodb:Scan"], "resource_arns": ["arn:aws:dynamodb:us-west-2:123456789012:table/approved"]},
    {"actions": ["secretsmanager:GetSecretValue"], "resource_arns": ["*"]},
    {"actions": ["secretsmanager:GetSecretValue"], "resource_arns": ["arn:aws:secretsmanager:us-west-2:123456789012:secret:approved*"]},
    {"actions": ["dynamodb:GetItem"], "resource_arns": ["arn:aws:dynamodb:us-west-2:123456789012:table/approved"]},
    {"actions": ["dynamodb:GetItem"], "resource_arns": ["arn:aws:dynamodb:us-west-2:123456789012:table/approved"],
     "dynamodb_isolation": "exact-partitions", "leading_key_prefixes": ["*"]},
    {"actions": ["dynamodb:GetItem"], "resource_arns": ["arn:aws:dynamodb:us-west-2:123456789012:table/approved"],
     "dynamodb_isolation": "dedicated-table"},
])
def test_native_permissions_reject_broad_discovery_unfenced_tables_or_wildcards(values):
    from aigp_console_api.providers.aws.native_permissions import NativePermission
    with pytest.raises(ValueError):
        NativePermission(permission_ref="permission:approved", **values)


def test_native_permissions_bind_exact_target_and_reviewed_table_isolation():
    from aigp_console_api.providers.aws.native_permissions import NativePermission
    scoped = NativePermission(permission_ref="permission:projection", actions=("dynamodb:Query",),
        resource_arns=("arn:aws:dynamodb:us-west-2:123456789012:table/approved",),
        dynamodb_isolation="exact-partitions", leading_keys=("OBS#first#acceptance",))
    _, _, _, composition, _, bindings, _, _, _ = native_fixture()
    approved = composition.entries[bindings[0].scope_ref]["approved"]
    data = approved.model_dump(mode="json")
    data["native_permissions"] = [scoped.model_dump(mode="json")]
    assert ApprovedApplicationAdapter.model_validate(data).native_permissions == (scoped,)
    data["native_permissions"][0]["resource_arns"] = ["arn:aws:dynamodb:us-east-1:123456789012:table/approved"]
    with pytest.raises(ValueError, match="account and Region"):
        ApprovedApplicationAdapter.model_validate(data)


def actual_compiled_draft(service, user, composition, binding):
    from aigp_console_api.onboarding_contracts import DraftCreatePayload, ValidatePayload
    domain = service.contract_configuration_service
    approved = composition.entries[binding.scope_ref]["approved"]
    inputs = compilation_fixture()
    values = inputs.draft.values.model_copy(update={"target_binding_ref": approved.target_binding_ref})
    configuration = domain.save_draft(binding, user, "journey-configuration", envelope(
        ConfigurationDraftValues, values), kind="configuration_draft")
    compiled = domain.compile(binding, user, "journey-compile", envelope(ConfigurationCompilePayload,
        dict(source_subject_ref=approved.source.source_subject_ref, target_binding_ref=approved.target_binding_ref,
             parent_read_set_refs=approved.parent_read_set_refs), revision=configuration.revision, subject=configuration.ref))
    generated_manifest = next(item for item in compiled.artifact_manifest if item.filename == "bundle.manifest.json")
    draft = service.create_draft(binding, user, "journey-draft", envelope(DraftCreatePayload, dict(
        source_revision=composition.entries[binding.scope_ref]["profile"].source_revision,
        sdk_release_ref=compiled.sdk_release_ref, selected_capability_ids=compiled.selected_capabilities,
        system_manifest_ref=generated_manifest.artifact_ref, owner_configuration_draft_refs=[configuration.ref],
        requested_service_refs=[], partner_mode="controlled")))
    snapshot = service.validate_draft(binding, draft.ref, user, "journey-validate", envelope(ValidatePayload,
        dict(source_attestation_ref=approved.source.source_model_attestation.artifact_ref),
        revision=draft.revision, subject=draft.ref))
    return configuration, compiled, draft, snapshot


def actual_activation(service, user, binding, snapshot):
    projection = service.create_plan(binding, user, "journey-plan", envelope(PlanCreatePayload,
        dict(purpose="activation", subject={"kind": "effective-binding-snapshot",
            "snapshot_ref": snapshot.ref, "snapshot_digest": snapshot.snapshot_digest})))
    approved = service.approve(binding, projection["plan"].ref, second_approver(user), "journey-review", envelope(ApprovalPayload,
        dict(plan_digest=projection["plan"].plan_digest, decision="approve", reason_code="reviewed-full-journey"),
        revision=projection["status"].revision, subject=projection["status"].ref))
    return service.apply(binding, approved["plan"].ref, user, "journey-apply", envelope(ApplyPayload,
        dict(plan_digest=approved["plan"].plan_digest, approval_ref=approved["status"].approval_ref),
        revision=approved["status"].revision, subject=approved["status"].ref))


def test_complete_signed_source_compile_validate_review_apply_activate_journey_without_invented_snapshot():
    service, repo, user, composition, _, bindings, factory, _, _ = native_fixture()
    for binding in bindings:
        configuration, compiled, _draft, snapshot = actual_compiled_draft(service, user, composition, binding)
        assert snapshot.configuration_digest == compiled.configuration_digest
        assert any(item.subject_ref == configuration.ref for item in snapshot.read_set)
        assert repo.get_artifact(binding.scope_ref, snapshot.canonical_artifact)
        assert not service.summary(binding)["ordinary_traffic_verified"]
        operation = actual_activation(service, user, binding, snapshot)
        result = OnboardingExecutor(service).run(binding.scope_ref, operation.ref)
        assert result.state == "succeeded" and service.summary(binding)["ordinary_traffic_verified"]
    assert factory.starts == [binding.scope_ref for binding in bindings]


def test_authentic_signed_source_without_platform_only_mappings_compiles_complete_journey():
    service, _, user, composition, _, bindings, factory, kms, sources = native_fixture(
        omitted_owner_mappings=("config", "contracts"))
    for binding, (_approved, manifest) in zip(bindings, sources, strict=True):
        assert {"config", "contracts"}.isdisjoint(mapping.owner for mapping in manifest.owner_mappings)
        _configuration, compiled, _draft, snapshot = actual_compiled_draft(
            service, user, composition, binding)
        assert compiled.status == "ready_for_certification" and not compiled.blockers
        assert {"config", "contracts"}.issubset(compiled.selected_capabilities)
        operation = actual_activation(service, user, binding, snapshot)
        assert OnboardingExecutor(service).run(binding.scope_ref, operation.ref).state == "succeeded"
    assert kms.requests and len(factory.starts) == 2


@pytest.mark.parametrize("owner", ["gateway", "identity", "observability", "context", "prompts"])
def test_signed_source_missing_application_consuming_mapping_is_denied(owner):
    service, _, user, composition, _, bindings, factory, kms, _sources = native_fixture(
        omitted_owner_mappings=(owner,))
    with pytest.raises(HTTPException) as error:
        actual_compiled_draft(service, user, composition, bindings[0])
    assert error.value.status_code == 409 and "Signed owner mappings" in error.value.detail["message"]
    assert kms.requests and not factory.starts


@pytest.mark.parametrize("drift", ["draft", "parent", "rule", "signed-mapping"])
def test_platform_only_owner_schema_fence_is_required_with_or_without_consumer_mapping(drift):
    omissions = () if drift == "signed-mapping" else ("config", "contracts")
    service, _, user, composition, _, bindings, factory, _kms, _sources = native_fixture(
        omitted_owner_mappings=omissions)
    binding = bindings[0]
    approved = composition.entries[binding.scope_ref]["approved"]
    inputs = compilation_fixture()
    values = inputs.draft.values.model_copy(update={"target_binding_ref": approved.target_binding_ref})
    if drift == "draft":
        values = values.model_copy(update={"owner_schema_refs": {**values.owner_schema_refs,
                                                                "config": "schema:unapproved-config"}})
    elif drift == "parent":
        approved = approved.model_copy(update={"parent_profiles": tuple(
            parent.model_copy(update={"schema_ref": "schema:unapproved-config"}) if parent.owner == "config"
            else parent for parent in approved.parent_profiles)})
    elif drift == "rule":
        approved = approved.model_copy(update={"rule_sets": tuple(
            rule.model_copy(update={"owner_schema_ref": "schema:unapproved-config"})
            if rule.capability == "config" else rule for rule in approved.rule_sets)})
    else:
        # Source authentication remains intact. Changed deployment parent/rule
        # authority cannot relabel an authentic signed mapping to another schema.
        values = values.model_copy(update={"owner_schema_refs": {**values.owner_schema_refs,
                                                                "config": "schema:unapproved-config"}})
        approved = approved.model_copy(update={
            "parent_profiles": tuple(parent.model_copy(update={"schema_ref": "schema:unapproved-config"})
                                     if parent.owner == "config" else parent
                                     for parent in approved.parent_profiles),
            "rule_sets": tuple(rule.model_copy(update={"owner_schema_ref": "schema:unapproved-config"})
                               if rule.capability == "config" else rule for rule in approved.rule_sets)})
    composition.entries[binding.scope_ref]["approved"] = approved
    draft = inputs.draft.model_copy(update={"scope_ref": binding.scope_ref, "values": values})
    with pytest.raises(HTTPException) as error:
        composition.compilation_inputs(binding, draft, ConfigurationCompilePayload(
            source_subject_ref=approved.source.source_subject_ref,
            target_binding_ref=approved.target_binding_ref, parent_read_set_refs=approved.parent_read_set_refs), user)
    assert error.value.status_code == 409 and "Signed owner mappings" in error.value.detail["message"]
    assert not factory.starts


def test_changed_configuration_draft_invalidates_validated_snapshot_before_activation():
    service, _, user, composition, _, bindings, factory, _, _ = native_fixture()
    binding = bindings[0]
    configuration, _, _, snapshot = actual_compiled_draft(service, user, composition, binding)
    service.contract_configuration_service.save_draft(binding, user, "changed-before-activation",
        envelope(ConfigurationDraftValues, configuration.values, revision=configuration.revision,
                 subject=configuration.ref), kind="configuration_draft", ref=configuration.ref)
    with pytest.raises(HTTPException) as stale:
        actual_activation(service, user, binding, snapshot)
    assert stale.value.status_code == 409 and not factory.starts


def test_foreign_manifest_cannot_validate_an_application_draft():
    from aigp_console_api.onboarding_contracts import DraftCreatePayload, ValidatePayload
    service, _, user, composition, _, bindings, factory, _, _ = native_fixture()
    first_configuration, compiled, _, snapshot = actual_compiled_draft(service, user, composition, bindings[0])
    target = bindings[1]
    draft = service.create_draft(target, user, "foreign-source-draft", envelope(DraftCreatePayload, dict(
        source_revision="1" * 40, sdk_release_ref=compiled.sdk_release_ref,
        selected_capability_ids=compiled.selected_capabilities,
        system_manifest_ref=snapshot.canonical_artifact.artifact_ref,
        owner_configuration_draft_refs=[first_configuration.ref], requested_service_refs=[], partner_mode="controlled")))
    with pytest.raises(HTTPException):
        service.validate_draft(target, draft.ref, user, "foreign-source-validate", envelope(
            ValidatePayload, {}, revision=draft.revision, subject=draft.ref))
    assert not factory.starts
