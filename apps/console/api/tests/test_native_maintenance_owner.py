"""Actual local signatures and finite native transcripts; no AWS or tool calls."""

from __future__ import annotations

import base64
import hashlib
import io
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from pydantic import ValidationError

from apps.console.api.tests.test_approved_application_onboarding import native_fixture, store
from apps.console.api.tests.test_native_coordination_owner import (
    ACCOUNT,
    GATEWAY,
    OWNER_KEY,
    REGION,
    TABLE,
    TOOL,
    WRITER,
    ClosedNativeClients,
    OwnerSigningKms,
    acceptance,
    approved_with_policy,
    policy_for,
)
from apps.console.api.tests.test_onboarding_coordination import (
    SCOPE,
    SOURCE,
    Scenario,
    assert_original_unchanged,
    envelope,
)
from aigp_console_api.onboarding.attestations import dsse_pae
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationBinding,
    CoordinationMaintenanceManifest,
)
from aigp_console_api.onboarding.coordination_maintenance import (
    STATUS_KIND,
    CoordinationMaintenanceService,
    MaintenanceHoldStatus,
    MaintenanceOwnerVerification,
)
from aigp_console_api.onboarding.maintenance_review import (
    MAINTENANCE_REVIEW_KIND,
    MaintenanceReviewService,
)
from aigp_console_api.onboarding.maintenance_review_contracts import (
    MaintenanceClassification,
    MaintenanceReviewPayload,
)
from aigp_console_api.onboarding_contracts import (
    ReadSetSubject,
    TargetFence,
    canonical_bytes,
    content_digest,
)
from aigp_console_api.providers.aws import coordination_read_verifier as read_verifier
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter
from aigp_console_api.providers.aws.coordination_maintenance_owner import (
    PAYLOAD_TYPE,
    ApprovedNativeMaintenancePolicy,
    NativeMaintenanceOwnerPort,
)
from aigp_console_api.providers.aws.coordination_owner import (
    NativeCoordinationOwnerPort,
    native_read_projection,
)
from aigp_console_api.providers.aws.coordination_read_verifier import (
    NativeReadInventory,
    NativeReadVerifierBinding,
)


class NativeMaintenanceFixture:
    def __init__(self):
        self.scenario = Scenario()
        s = self.scenario
        del s.repository.records[(TARGET_SCOPE, "target", s.old_fence.ref)]
        s.old_fence = s.old_fence.model_copy(update={"ref": target_fence_ref(GATEWAY)})
        s.repository.insert(TARGET_SCOPE, "target", s.old_fence.ref, s.old_fence)
        s.original_records = dict(s.repository.records)
        s.acceptance = acceptance(s.binding)
        self.legacy = s.coordination._legacy(s.binding, s.old_operation.ref, s.old_effect.ref, GATEWAY)
        policy = policy_for(s.binding, self.legacy, source_artifact=s.old_snapshot.canonical_artifact)
        self.policy = ApprovedNativeMaintenancePolicy(
            policy_ref="maintenance-policy:controlled",
            owner_ref=policy.owner_ref,
            infrastructure_binding=CoordinationBinding(
                domain="shared-infrastructure", security_domain_ref=s.binding.security_domain_ref,
                shared_resource_ref=GATEWAY),
            legacy_scope_ref=policy.legacy_scope_ref, legacy_operation_ref=policy.legacy_operation_ref,
            legacy_effect_ref=policy.legacy_effect_ref, legacy_source_digest=policy.legacy_source_digest,
            legacy_source_artifact=policy.legacy_source_artifact,
            legacy_payload_digest=policy.legacy_payload_digest,
            owner_signers=policy.owner_signers, read_pins=policy.read_pins,
        )
        actual = native_fixture()
        self.source_composition, self.source_binding = actual[3], actual[5][0]
        self.source_entry = self.source_composition.entry(self.source_binding)
        self.manifest = self.source_composition.manifest(self.source_binding, self.source_entry)
        self.source_digest = content_digest(self.manifest.source_binding)
        base = approved_with_policy(actual[8][0][0], policy)
        self.approved = ApprovedApplicationAdapter.model_validate({
            **base.model_dump(mode="json"), "coordination_policies": (),
            "maintenance_policies": (self.policy,),
            "allowed_target_identities": (*base.allowed_target_identities, GATEWAY),
        })
        after_values = {**self.approved.configuration, "maintenance_stage": "reviewed-after"}
        self.after = ApprovedApplicationAdapter.model_validate({
            **self.approved.model_dump(mode="json"), "configuration": after_values,
            "configuration_digest": content_digest(after_values),
        })
        self.entry = {"approved": self.approved}
        self.kms = OwnerSigningKms()
        self.native = ClosedNativeClients(self.policy.read_pins)
        self.actor_calls = 0
        self.actor_current = True
        self.composition = SimpleNamespace(
            repository=s.repository, service=s.service, coordination=s.coordination,
            entry=self.current_entry, manifest=self.current_manifest,
        )
        self.port = NativeMaintenanceOwnerPort(self.composition, self.policy, clients={
            ("kms", REGION): self.kms, ("lambda", REGION): self.native,
            ("bedrock-agentcore-control", REGION): self.native,
            ("cognito-idp", REGION): self.native, ("dynamodb", REGION): self.native,
        }, authority_check=self.authority)
        self.maintenance_manifest = CoordinationMaintenanceManifest(
            infrastructure_binding=self.policy.infrastructure_binding,
            legacy_snapshot_digest=self.legacy.digest,
            manifest_artifact=s.artifact("native-maintenance", {"fields": ["/Timeout", "/Environment"]}),
            resource_refs=(GATEWAY, TOOL, WRITER), permitted_operation_codes=("update-runtime",),
            changed_field_paths=("/Timeout", "/Environment"),
            before_configuration_digest=content_digest(self.approved),
            expected_configuration_digest=content_digest(self.after),
            expected_source_digest=self.source_digest,
            invariant_digest=content_digest({"outcome": "UNKNOWN", "ceiling_usd": "0.160005"}),
        )
        now = datetime.now(UTC)
        participants = (s.acceptance, s.acceptance.model_copy(update={
            "application_ref": "application:second", "environment": "environment:validation",
            "scope_ref": "application-environment:second-validation",
            "workload_client_ref": "workload-client:second",
        }))
        self.classification = MaintenanceClassification(
            scope_ref=SCOPE, legacy_snapshot_digest=self.legacy.digest,
            legacy_source_digest=self.policy.legacy_source_digest,
            legacy_source_artifact=self.policy.legacy_source_artifact,
            infrastructure_binding=self.policy.infrastructure_binding,
            effect_class="bounded-read-only-application-acceptance", original_outcome="unresolved",
            owner_ref=self.policy.owner_ref, owner_grant_ref="owner-grant:native-maintenance",
            source_digest=self.source_digest,
            before_configuration_digest=content_digest(self.approved),
            expected_configuration_digest=content_digest(self.after),
            expected_source_digest=self.source_digest,
            invariant_digest=self.maintenance_manifest.invariant_digest,
            manifest_digest=content_digest(self.maintenance_manifest),
            participating_bindings=participants, inventory_digest=content_digest(participants),
            inventory_complete=True, classification_verified=True, old_dispatch_excluded=True,
            participating_writers_excluded=True, legacy_records_preserved=True,
            financial_obligations_preserved=True, owner_authority_current=True,
            evidence_artifact=s.owner_artifact,
            read_set=(ReadSetSubject(
                subject_ref="owner-policy:controlled", subject_kind="owner-policy",
                logical_revision=1, digest=SOURCE, observed_at=now,
                invalidation_rule_ref="rule:exact-maintenance-source",
            ),),
            observed_at=now, expires_at=now + timedelta(minutes=2),
            not_before=now - timedelta(seconds=1), permission_expires_at=now + timedelta(minutes=3),
        )
        self.before_digests = self.digests()
        self.port.classification_artifact = self.packet("classification", self.classification)
        self.reviews = MaintenanceReviewService(s.coordination, owner_port=self.port)
        self.maintenance = CoordinationMaintenanceService(s.coordination, owner_port=self.port)

    def current_entry(self, binding):
        assert binding == self.scenario.binding
        return self.entry

    def current_manifest(self, binding, entry):
        assert binding == self.scenario.binding and entry is self.entry
        return self.source_composition.manifest(self.source_binding, self.source_entry)

    def authority(self):
        self.actor_calls += 1
        if not self.actor_current:
            raise ValueError("Controlled finite actor authority revoked")

    def digests(self):
        return {
            pin.ref: content_digest(native_read_projection(pin, self.native.views[pin.resource_arn]))
            for pin in self.policy.read_pins
        }

    def packet(self, phase, proof, *, key=None, key_id=OWNER_KEY, digests=None, change=None):
        values = dict(
            schema_version="aigp.coordination-maintenance-statement.v1",
            policy_digest=content_digest(self.policy), phase=phase,
            native_read_digests=self.digests() if digests is None else digests,
            proof=proof.model_dump(mode="json", exclude={"evidence_artifact"}),
        )
        if change:
            values.update(change)
        payload = canonical_bytes(values)
        signature = (key or self.kms.key).sign(dsse_pae(PAYLOAD_TYPE, payload), ec.ECDSA(hashes.SHA256()))
        return store(self.scenario.repository, SCOPE, {
            "payloadType": PAYLOAD_TYPE, "payload": base64.b64encode(payload).decode(),
            "signatures": [{"keyid": key_id, "sig": base64.b64encode(signature).decode()}],
        }, schema="schema:maintenance-owner-envelope")

    def acquire(self):
        s = self.scenario
        self.review = self.reviews.create(s.binding, s.user, "native-prephase",
            envelope(MaintenanceReviewPayload, {
                "legacy_operation_ref": self.legacy.operation_ref,
                "legacy_effect_ref": self.legacy.effect_ref,
                "legacy_target_identity": GATEWAY, "manifest": self.maintenance_manifest,
            }))
        self.hold = self.maintenance.acquire(s.binding, self.review.ref, self.maintenance_manifest,
                                           review_kind=MAINTENANCE_REVIEW_KIND)
        return self.hold

    def prepare_release(self, *, changes=None):
        s = self.scenario
        self.entry["approved"] = self.after
        self.native.views[TOOL]["Timeout"] = 120
        self.native.views[WRITER]["Timeout"] = 150
        status = s.repository.get(SCOPE, STATUS_KIND, self.maintenance._status_ref(self.hold.ref),
                                  MaintenanceHoldStatus)
        fence = s.repository.get(TARGET_SCOPE, "target", self.hold.infrastructure_fence_ref,
                                 TargetFence)
        now = datetime.now(UTC)
        values = dict(
            scope_ref=SCOPE, hold_ref=self.hold.ref, hold_digest=self.hold.hold_digest,
            hold_status_revision=status.revision, infrastructure_fence_revision=fence.revision,
            manifest_digest=content_digest(self.hold.manifest),
            legacy_snapshot_digest=self.legacy.digest, inventory_digest=self.hold.permit.inventory_digest,
            infrastructure_binding=self.policy.infrastructure_binding,
            owner_ref=self.policy.owner_ref, owner_grant_ref="owner-grant:native-release",
            source_digest=self.source_digest, configuration_digest=content_digest(self.after),
            invariant_digest=self.hold.manifest.invariant_digest,
            provider_readback_verified=True, owner_authority_current=True,
            participating_writers_excluded=True, legacy_records_preserved=True,
            financial_obligations_preserved=True, evidence_artifact=s.owner_artifact,
            read_set=self.classification.read_set, observed_at=now,
            expires_at=now + timedelta(minutes=2), not_before=now - timedelta(seconds=1),
            permission_expires_at=now + timedelta(minutes=3),
        )
        values.update(changes or {})
        self.release_proof = MaintenanceOwnerVerification(**values)
        self.port.release_artifact = self.packet("release", self.release_proof)


def test_independent_signed_prephase_hold_and_release_have_no_acceptance_or_provider_mutations():
    f = NativeMaintenanceFixture()
    assert f.approved.coordination_policies == ()
    hold = f.acquire()
    assert hold.review_kind == MAINTENANCE_REVIEW_KIND
    f.prepare_release()
    release = f.maintenance.release(f.scenario.binding, hold.ref)
    assert release.verification.source_digest == f.source_digest
    assert release.verification.configuration_digest == content_digest(f.after)
    assert {name for name, _ in f.native.calls} == {
        "get_function_configuration", "get_gateway", "describe_user_pool_client", "get_item"}
    assert f.actor_calls == 6  # Classification, acquire, release each recheck before/after reads.
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", [
    {"legacy_source_digest": "sha256:" + "a" * 64},
    {"legacy_payload_digest": "sha256:" + "a" * 64},
    {"legacy_effect_ref": "effect:another"},
    {"legacy_scope_ref": "application-environment:another"},
])
def test_even_owner_signature_does_not_override_original_source_or_effect(change):
    f = NativeMaintenanceFixture()
    f.policy = ApprovedNativeMaintenancePolicy.model_validate({
        **f.policy.model_dump(mode="json"), **change})
    f.port.policy = f.policy
    f.port.classification_artifact = f.packet("classification", f.classification)
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not f.native.calls
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("change", [
    {"source_digest": "sha256:" + "a" * 64},
    {"before_configuration_digest": "sha256:" + "a" * 64},
    {"scope_ref": "application-environment:another"},
    {"owner_ref": "owner:another"},
])
def test_signed_prephase_cannot_rebind_current_installed_source_configuration_or_scope(change):
    f = NativeMaintenanceFixture()
    f.classification = f.classification.model_copy(update=change)
    f.port.classification_artifact = f.packet("classification", f.classification)
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not f.native.calls


@pytest.mark.parametrize("mode", ["untrusted-key", "disabled-key", "wrong-phase", "self-reference"])
def test_signed_envelope_requires_separate_platform_key_closed_phase_and_no_self_hash(mode):
    f = NativeMaintenanceFixture()
    if mode == "untrusted-key":
        f.port.classification_artifact = f.packet("classification", f.classification,
                                                key=ec.generate_private_key(ec.SECP256R1()))
    elif mode == "disabled-key":
        f.kms.enabled = False
    elif mode == "wrong-phase":
        f.port.classification_artifact = f.packet("release", f.classification)
    else:
        proof = f.classification.model_dump(mode="json")
        f.port.classification_artifact = f.packet("classification", f.classification,
                                                change={"proof": proof})
    with pytest.raises((ValueError, ValidationError)):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert not f.native.calls


@pytest.mark.parametrize("purpose", ["tool-runtime", "workload-identity", "shared-route",
                                     "writer-exclusion", "legacy-financial-obligation"])
def test_missing_native_evidence_class_fails_before_any_provider_read(purpose):
    f = NativeMaintenanceFixture()
    with pytest.raises(ValidationError):
        ApprovedNativeMaintenancePolicy.model_validate({
            **f.policy.model_dump(mode="json"),
            "read_pins": [pin for pin in f.policy.read_pins if pin.purpose != purpose],
        })


@pytest.mark.parametrize("resource,field,value", [
    (TOOL, "Timeout", 121), (WRITER, "Timeout", 151),
    (TOOL, "CodeSha256", "unreviewed-source"), (TOOL, "Environment", {"Variables": {}}),
    (GATEWAY, "authorizerConfiguration", {"customJWTAuthorizer": {"allowedClients": ["another"]}}),
    (TABLE, "Item", {"state": {"S": "released"}}),
])
def test_native_change_after_signed_classification_denies_hold_without_financial_mutation(resource, field, value):
    f = NativeMaintenanceFixture()
    f.native.views[resource][field] = value
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_revocation_during_native_reads_and_missing_actor_resolver_fail_closed():
    for resolver in ("missing", "revoked"):
        f = NativeMaintenanceFixture()
        if resolver == "missing":
            f.port.authority_check = None
        else:
            f.native.after_read = lambda _: setattr(f, "actor_current", False)
        with pytest.raises(ValueError):
            f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
        assert_original_unchanged(f.scenario)


def test_permission_expiring_during_native_reads_is_not_renewed(monkeypatch):
    f = NativeMaintenanceFixture()
    start = f.classification.observed_at
    clock = {"now": start}

    class Clock:
        @classmethod
        def now(cls, _tz):
            return clock["now"]

    monkeypatch.setattr("aigp_console_api.providers.aws.coordination_maintenance_owner.datetime", Clock)
    f.native.after_read = lambda _: clock.update(now=start + timedelta(minutes=4))
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("field", ["source_digest", "configuration_digest", "invariant_digest",
                                  "hold_digest", "inventory_digest"])
def test_release_packet_cannot_change_final_source_configuration_hold_or_complete_inventory(field):
    f = NativeMaintenanceFixture()
    f.acquire()
    f.prepare_release(changes={field: "sha256:" + "a" * 64})
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.release(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_mutually_signed_release_still_preserves_original_unknown_financial_fingerprint():
    f = NativeMaintenanceFixture()
    f.acquire()
    f.native.views[TABLE]["Item"]["amount"] = {"N": "0"}
    f.prepare_release()  # A valid owner signature over the changed current view is insufficient.
    before = dict(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.maintenance.release(f.scenario.binding, f.hold.ref)
    assert f.scenario.repository.records == before
    assert_original_unchanged(f.scenario)


def test_removed_installed_policy_cannot_be_reauthorized_by_fresh_owner_signature():
    f = NativeMaintenanceFixture()
    f.entry["approved"] = ApprovedApplicationAdapter.model_validate({
        **f.approved.model_dump(mode="json"), "maintenance_policies": ()})
    f.classification = f.classification.model_copy(update={
        "before_configuration_digest": content_digest(f.entry["approved"])})
    f.maintenance_manifest = f.maintenance_manifest.model_copy(update={
        "before_configuration_digest": content_digest(f.entry["approved"])})
    f.classification = f.classification.model_copy(update={
        "manifest_digest": content_digest(f.maintenance_manifest)})
    f.port.classification_artifact = f.packet("classification", f.classification)
    with pytest.raises(ValueError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)


def test_before_statement_can_expire_while_held_but_fresh_signed_release_is_required(monkeypatch):
    f = NativeMaintenanceFixture()
    f.acquire()
    f.prepare_release()
    now = f.classification.observed_at + timedelta(minutes=6)
    proof = f.release_proof.model_copy(update={
        "observed_at": now, "expires_at": now + timedelta(minutes=1),
        "not_before": now, "permission_expires_at": now + timedelta(minutes=2),
    })
    f.port.release_artifact = f.packet("release", proof)

    class Clock:
        @classmethod
        def now(cls, _tz):
            return now

    monkeypatch.setattr("aigp_console_api.providers.aws.coordination_maintenance_owner.datetime", Clock)
    f.maintenance.clock = lambda: now
    release = f.maintenance.release(f.scenario.binding, f.hold.ref)
    assert release.verification.observed_at == now
    assert_original_unchanged(f.scenario)


def test_envelope_proof_cannot_add_browser_provider_selectors():
    f = NativeMaintenanceFixture()
    proof = f.classification.model_dump(mode="json", exclude={"evidence_artifact"})
    proof["provider_endpoint"] = "https://caller.invalid"
    f.port.classification_artifact = f.packet("classification", f.classification,
                                            change={"proof": proof})
    with pytest.raises(ValidationError):
        f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)


def test_maintenance_policy_does_not_change_original_sdk_or_ordinary_admission_records():
    f = NativeMaintenanceFixture()
    before = deepcopy(f.scenario.repository.records)
    f.port.classify(f.scenario.binding, f.legacy, f.maintenance_manifest)
    assert f.scenario.repository.records == before
    assert f.scenario.old_operation.state == "reconciliation_required"
    assert f.scenario.old_effect.state == "uncertain"
    assert f.scenario.old_fence.unresolved
    assert f.approved.account_id == ACCOUNT


class DelegatedMaintenanceFixture:
    """Real owner/service/handler composition, with no API Cognito privilege."""

    def __init__(self, monkeypatch, *, mode="approved"):
        self.f = NativeMaintenanceFixture()
        f = self.f
        self.api_client_calls = []
        self.identity_calls = []
        self.invocations = []
        self.replies = []
        self.s3_calls = []
        self.function = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:owned-read-verifier:7"
        identity_pin = next(pin for pin in f.policy.read_pins if pin.kind == "cognito-client")
        inventory_pin = identity_pin if mode != "wrong-physical-client" else identity_pin.model_copy(
            update={"client_id": "anothercontrolledclient"})
        self.inventory = NativeReadInventory.create((
            {"scope_ref": f.scenario.binding.scope_ref, "pin": inventory_pin},
        ))
        binding = None if mode == "missing-binding" else NativeReadVerifierBinding(
            function_arn=self.function, inventory_digest=self.inventory.inventory_digest)
        f.approved = ApprovedApplicationAdapter.model_validate({
            **f.approved.model_dump(mode="json"), "coordination_read_verifier": binding,
        })
        f.after = ApprovedApplicationAdapter.model_validate({
            **f.after.model_dump(mode="json"), "coordination_read_verifier": binding,
        })
        f.entry["approved"] = f.approved
        f.maintenance_manifest = f.maintenance_manifest.model_copy(update={
            "before_configuration_digest": content_digest(f.approved),
            "expected_configuration_digest": content_digest(f.after),
        })
        f.classification = f.classification.model_copy(update={
            "before_configuration_digest": content_digest(f.approved),
            "expected_configuration_digest": content_digest(f.after),
            "manifest_digest": content_digest(f.maintenance_manifest),
        })
        f.port.classification_artifact = f.packet("classification", f.classification)
        raw = canonical_bytes(self.inventory)
        variables = {
            "AIGP_NATIVE_READ_ACCOUNT_ID": ACCOUNT,
            "AIGP_NATIVE_READ_REGION": REGION,
            "AIGP_NATIVE_READ_INVENTORY_BUCKET": "controlled-owned-inventory",
            "AIGP_NATIVE_READ_INVENTORY_KEY": "approved-platform/native-reads/controlled.json",
            "AIGP_NATIVE_READ_INVENTORY_VERSION": "controlled-version-7",
            "AIGP_NATIVE_READ_INVENTORY_SHA256": hashlib.sha256(raw).hexdigest(),
        }
        for key, value in variables.items():
            monkeypatch.setenv(key, value)
        fixture = self

        class ApiCognitoDenied:
            def describe_user_pool_client(self, **arguments):
                fixture.api_client_calls.append(arguments)
                raise AssertionError("Hosted API has no credential-bearing Cognito permission")

        class VerifierCognito:
            def describe_user_pool_client(self, **arguments):
                fixture.identity_calls.append(arguments)
                return f.native.describe_user_pool_client(**arguments)

        class InventoryS3:
            def get_object(self, **arguments):
                assert arguments == {
                    "Bucket": variables["AIGP_NATIVE_READ_INVENTORY_BUCKET"],
                    "Key": variables["AIGP_NATIVE_READ_INVENTORY_KEY"],
                    "VersionId": variables["AIGP_NATIVE_READ_INVENTORY_VERSION"],
                    "ExpectedBucketOwner": ACCOUNT,
                }
                fixture.s3_calls.append(arguments)
                return {"VersionId": arguments["VersionId"], "Body": io.BytesIO(raw)}

        def verifier_client(service, region):
            assert region == REGION
            assert service in {"s3", "cognito-idp"}
            return InventoryS3() if service == "s3" else VerifierCognito()

        monkeypatch.setattr(read_verifier, "_client", verifier_client)

        class FixedLambda:
            def invoke(self, **arguments):
                assert arguments["FunctionName"] == fixture.function
                assert arguments["InvocationType"] == "RequestResponse"
                assert set(arguments) == {"FunctionName", "InvocationType", "Payload"}
                event = read_verifier.parse_finite_json(arguments["Payload"], maximum_bytes=4096)
                assert set(event) == {
                    "protocol", "scope_ref", "pin_ref", "pin_digest",
                    "inventory_digest", "expected_digest",
                }
                fixture.invocations.append(event)
                reply = read_verifier.lambda_handler(event, None)
                if mode == "tampered-echo" and "pin_digest" in reply:
                    reply["pin_digest"] = "sha256:" + "a" * 64
                fixture.replies.append(reply)
                return {
                    "StatusCode": 200, "ExecutedVersion": "7",
                    "Payload": io.BytesIO(canonical_bytes(reply)),
                }

        monkeypatch.setenv("AIGP_CONSOLE_COORDINATION_NATIVE_READ_MODE", "delegate")
        # This uses the same uninjected API constructor as hosted composition.
        f.port.reader = NativeCoordinationOwnerPort(f.composition)
        assert not f.port.reader.direct_client_reads
        f.port.reader.clients.update({
            ("kms", REGION): f.kms, ("lambda", REGION): f.native,
            ("bedrock-agentcore-control", REGION): f.native,
            ("dynamodb", REGION): f.native, ("cognito-idp", REGION): ApiCognitoDenied(),
            ("lambda-native-read", REGION): FixedLambda(),
        })


def test_hosted_delegate_classifies_acquires_and_releases_through_pinned_inventory_handler(monkeypatch):
    delegated = DelegatedMaintenanceFixture(monkeypatch)
    f = delegated.f
    hold = f.acquire()
    f.prepare_release()
    release = f.maintenance.release(f.scenario.binding, hold.ref)
    assert release.verification.configuration_digest == content_digest(f.after)
    assert len(delegated.invocations) == len(delegated.identity_calls) == len(delegated.s3_calls) == 3
    identity_pin = next(pin for pin in f.policy.read_pins if pin.kind == "cognito-client")
    assert all(event["pin_digest"] == content_digest(identity_pin)
               and event["scope_ref"] == f.scenario.binding.scope_ref
               for event in delegated.invocations)
    assert not delegated.api_client_calls
    assert all(set(reply) == {
        "protocol", "scope_ref", "pin_ref", "pin_digest", "inventory_digest",
        "observed_at", "expires_at", "digest",
    } for reply in delegated.replies)
    assert "must-never-escape" not in canonical_bytes(delegated.replies).decode()
    assert f.actor_calls == 6
    assert_original_unchanged(f.scenario)


@pytest.mark.parametrize("mode", ["missing-binding", "wrong-physical-client", "tampered-echo"])
def test_hosted_delegate_denies_missing_or_different_physical_authority_before_hold(monkeypatch, mode):
    delegated = DelegatedMaintenanceFixture(monkeypatch, mode=mode)
    f = delegated.f
    before = deepcopy(f.scenario.repository.records)
    with pytest.raises(HTTPException):
        f.acquire()
    assert f.scenario.repository.records == before
    assert not delegated.api_client_calls
    if mode != "tampered-echo":
        assert not delegated.identity_calls
    assert_original_unchanged(f.scenario)
