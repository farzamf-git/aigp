"""Independent signed pre-maintenance classification and native release proof.

This port cannot admit an application, run a tool, alter financial state or
execute a CloudFormation change. The installed platform selects the resources
and signers. A command may select only a scoped, immutable signed packet.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime

from pydantic import Field, model_serializer, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.attestations import EnvelopeSignature, dsse_pae
from aigp_console_api.onboarding.canonical import parse_finite_json
from aigp_console_api.onboarding.coordination_contracts import CoordinationBinding
from aigp_console_api.onboarding.coordination_maintenance import (
    CoordinationMaintenanceService,
    MaintenanceContinuationVerification,
    MaintenanceOwnerVerification,
    MaintenancePermit,
)
from aigp_console_api.onboarding.maintenance_review_contracts import MaintenanceClassification
from aigp_console_api.onboarding_contracts import ArtifactRef, content_digest
from aigp_console_api.providers.aws.coordination_owner import (
    ApprovedCoordinationOwnerSigner,
    Digest,
    NativeCoordinationOwnerPort,
    NativeCoordinationReadPin,
    Ref,
)

PAYLOAD_TYPE = "application/vnd.aigp.coordination-maintenance+json"


class ApprovedProtectedMaintenanceParticipant(ImmutableSchema):
    """Finite deployment-approved selectors, independently classified by owner."""

    acceptance_binding: CoordinationBinding
    legacy_scope_ref: Ref
    legacy_operation_ref: Ref
    legacy_effect_ref: Ref
    legacy_source_digest: Digest
    legacy_source_artifact: ArtifactRef
    legacy_payload_digest: Digest

    @model_validator(mode="after")
    def exact_scope(self):
        if (
            self.acceptance_binding.domain != "application-acceptance"
            or self.legacy_scope_ref != self.acceptance_binding.scope_ref
        ):
            raise ValueError("Protected maintenance selectors require exact application scope")
        return self


class ApprovedNativeMaintenancePolicy(ImmutableSchema):
    """Separate bootstrap authority; it does not register an acceptance effect."""

    policy_ref: Ref
    owner_ref: Ref
    infrastructure_binding: CoordinationBinding
    legacy_scope_ref: Ref
    legacy_operation_ref: Ref
    legacy_effect_ref: Ref
    legacy_source_digest: Digest
    legacy_source_artifact: ArtifactRef
    legacy_payload_digest: Digest
    owner_signers: tuple[ApprovedCoordinationOwnerSigner, ...] = Field(min_length=1, max_length=8)
    read_pins: tuple[NativeCoordinationReadPin, ...] = Field(min_length=5, max_length=24)
    protected_participants: tuple[ApprovedProtectedMaintenanceParticipant, ...] = Field(
        default=(), max_length=8)

    @model_serializer(mode="wrap")
    def preserve_unprotected_wire(self, serializer):
        values = serializer(self)
        if not self.protected_participants:
            values.pop("protected_participants", None)
        return values

    @model_validator(mode="after")
    def independent_maintenance_authority(self):
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Maintenance policy requires a shared infrastructure binding")
        if len({pin.ref for pin in self.read_pins}) != len(self.read_pins):
            raise ValueError("Maintenance read pins require unique references")
        if len({signer.key_arn for signer in self.owner_signers}) != len(self.owner_signers):
            raise ValueError("Maintenance signer authority requires unique exact keys")
        if {pin.purpose for pin in self.read_pins} != {
            "tool-runtime", "workload-identity", "shared-route", "writer-exclusion",
            "legacy-financial-obligation",
        }:
            raise ValueError("Maintenance requires all five independent evidence classes")
        routes = tuple(pin for pin in self.read_pins if pin.purpose == "shared-route")
        if len(routes) != 1 or routes[0].resource_arn != self.infrastructure_binding.shared_resource_ref:
            raise ValueError("Maintenance route differs from exact infrastructure ownership")
        identities = tuple(value.acceptance_binding.identity for value in self.protected_participants)
        if len(set(identities)) != len(identities):
            raise ValueError("Protected maintenance policy cannot repeat participants")
        for value in self.protected_participants:
            if (
                value.acceptance_binding.security_domain_ref
                != self.infrastructure_binding.security_domain_ref
                or value.acceptance_binding.shared_resource_ref
                != self.infrastructure_binding.shared_resource_ref
            ):
                raise ValueError("Protected policy escapes shared resource ownership")
        return self


class NativeMaintenanceEnvelope(ImmutableSchema):
    payloadType: str = Field(pattern=r"^application/vnd\.aigp\.coordination-maintenance\+json$")
    payload: str = Field(min_length=1, max_length=512 * 1024)
    signatures: tuple[EnvelopeSignature, ...] = Field(min_length=1, max_length=8)


class ApprovedMaintenanceContinuationPolicy(ImmutableSchema):
    """Additional deployment approval for one exact immutable held manifest."""

    policy_ref: Ref
    maintenance_policy_ref: Ref
    maintenance_policy_digest: Digest
    hold_ref: Ref
    hold_digest: Digest
    manifest_digest: Digest


class NativeMaintenanceStatement(ImmutableSchema):
    schema_version: str = Field(pattern=r"^aigp\.coordination-maintenance-statement\.v1$")
    policy_digest: Digest
    phase: str = Field(pattern=r"^(classification|release|continuation)$")
    native_read_digests: dict[Ref, Digest] = Field(min_length=5, max_length=24)
    # The closed phase-specific model is validated after injecting the actual
    # envelope ArtifactRef. Keeping that reference outside its own signed bytes
    # prevents a signature/artifact self-hash cycle.
    proof: dict = Field(min_length=1, max_length=48)

    @model_validator(mode="after")
    def packet_has_no_self_reference(self):
        if "evidence_artifact" in self.proof:
            raise ValueError("The verifier supplies the actual signed envelope reference")
        return self


class NativeMaintenanceOwnerPort:
    """Installed signer + finite native reader, independent of released holds."""

    def __init__(self, composition, policy, *, classification_artifact=None,
                 release_artifact=None, continuation_artifact=None, continuation_policy_ref=None,
                 clients=None,
                 authority_check=None):
        self.composition = composition
        self.policy = ApprovedNativeMaintenancePolicy.model_validate(
            policy.model_dump(mode="json") if isinstance(policy, ApprovedNativeMaintenancePolicy) else policy)
        self.classification_artifact = classification_artifact
        self.release_artifact = release_artifact
        self.continuation_artifact = continuation_artifact
        self.continuation_policy_ref = continuation_policy_ref
        self.reader = NativeCoordinationOwnerPort(composition, clients=clients)
        self.authority_check = authority_check

    def _statement(self, binding, artifact, phase):
        if artifact is None:
            raise ValueError("An independently signed scoped owner packet is required")
        raw = self.composition.repository.get_artifact(binding.scope_ref, artifact)
        envelope = NativeMaintenanceEnvelope.model_validate(
            parse_finite_json(raw, maximum_bytes=512 * 1024))
        payload = base64.b64decode(
            envelope.payload + "=" * (-len(envelope.payload) % 4), altchars=b"-_", validate=True)
        from aigp_console_api.providers.aws.approved_adapters import KmsSourceVerifier
        verifier = KmsSourceVerifier(self.policy.owner_signers, clients={
            signer.key_arn: self.reader._client("kms", signer.key_arn.split(":")[3])
            for signer in self.policy.owner_signers
        })
        if len(payload) > 256 * 1024 or not verifier.verify(
            authenticated_bytes=dsse_pae(PAYLOAD_TYPE, payload), signatures=envelope.signatures,
        ):
            raise ValueError("Independent maintenance owner signature is unavailable")
        statement = NativeMaintenanceStatement.model_validate(
            parse_finite_json(payload, maximum_bytes=256 * 1024))
        if (statement.phase != phase or statement.policy_digest != content_digest(self.policy)
                or set(statement.native_read_digests) != {pin.ref for pin in self.policy.read_pins}):
            raise ValueError("Maintenance packet differs from exact installed owner policy")
        model = {
            "classification": MaintenanceClassification,
            "release": MaintenanceOwnerVerification,
            "continuation": MaintenanceContinuationVerification,
        }[phase]
        proof = model.model_validate({**statement.proof, "evidence_artifact": artifact})
        if (proof.scope_ref != binding.scope_ref or proof.owner_ref != self.policy.owner_ref
                or proof.infrastructure_binding != self.policy.infrastructure_binding
                or proof.infrastructure_binding.security_domain_ref != binding.security_domain_ref):
            raise ValueError("Signed maintenance packet escapes its exact owner/security domain")
        return statement, proof

    @staticmethod
    def _fresh(proof):
        now = datetime.now(UTC)
        if not (proof.observed_at <= now < proof.expires_at
                and proof.not_before <= now < proof.permission_expires_at):
            raise ValueError("Independent maintenance owner proof expired")

    def _current(self, binding, statement, proof, *, configuration_digest):
        if not callable(self.authority_check):
            raise ValueError("Current finite maintenance actor authority is required")
        self.authority_check()
        entry = self.composition.entry(binding)
        approved = entry["approved"]
        if tuple(policy for policy in approved.maintenance_policies
                 if policy.policy_ref == self.policy.policy_ref) != (self.policy,):
            raise ValueError("Current installed maintenance owner policy changed or was removed")
        manifest = self.composition.manifest(binding, entry)
        if (content_digest(manifest.source_binding) != proof.source_digest
                or content_digest(approved) != configuration_digest):
            raise ValueError("Maintenance source/configuration differs from actual installed authority")
        for signer in self.policy.owner_signers:
            if signer.key_arn.split(":")[3:5] != [approved.region, approved.account_id]:
                raise ValueError("Maintenance owner key escapes the approved account/Region")
        for pin in self.policy.read_pins:
            parts = pin.resource_arn.split(":")
            if parts[3:5] != [approved.region, approved.account_id]:
                raise ValueError("Maintenance read pin escapes the approved account/Region")
            service = "bedrock-agentcore-control" if pin.kind == "gateway" else parts[2]
            self.reader._client(service, parts[3])
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as executor:
            tuple(executor.map(
                lambda pin: self.reader._read(
                    pin, statement.native_read_digests[pin.ref], binding=binding),
                self.policy.read_pins,
            ))
        self.authority_check()
        self._fresh(proof)

    def classify(self, binding, legacy, manifest):
        statement, proof = self._statement(binding, self.classification_artifact, "classification")
        if (
            legacy.legacy_scope_ref != self.policy.legacy_scope_ref
            or legacy.operation_ref != self.policy.legacy_operation_ref
            or legacy.effect_ref != self.policy.legacy_effect_ref
            or legacy.legacy_target_identity != self.policy.infrastructure_binding.shared_resource_ref
            or legacy.payload_artifact.digest != self.policy.legacy_payload_digest
            or proof.legacy_snapshot_digest != legacy.digest
            or proof.legacy_source_digest != self.policy.legacy_source_digest
            or proof.legacy_source_artifact != self.policy.legacy_source_artifact
            or proof.manifest_digest != content_digest(manifest)
        ):
            raise ValueError("Maintenance classification differs from original immutable source/effect")
        self.reader._verify_legacy_source(self.policy, legacy)
        self._protected_sources(proof)
        self._current(binding, statement, proof, configuration_digest=proof.before_configuration_digest)
        return proof

    def _protected_sources(self, classification):
        """Policy pins selectors; independent signed evidence pins exact records."""
        if len(classification.protected_participants) != len(self.policy.protected_participants):
            raise ValueError("Signed protected inventory differs from approved finite selectors")
        if self.policy.protected_participants:
            if not callable(self.authority_check):
                raise ValueError("Current finite protected-scope read authority is required")
            self.authority_check()
        for approved, value in zip(
            self.policy.protected_participants, classification.protected_participants, strict=True,
        ):
            legacy = value.legacy
            if (
                value.acceptance_binding != approved.acceptance_binding
                or legacy.legacy_scope_ref != approved.legacy_scope_ref
                or legacy.operation_ref != approved.legacy_operation_ref
                or legacy.effect_ref != approved.legacy_effect_ref
                or legacy.payload_artifact.digest != approved.legacy_payload_digest
                or value.legacy_source_digest != approved.legacy_source_digest
                or value.legacy_source_artifact != approved.legacy_source_artifact
                or not all((value.classification_verified, value.dispatch_excluded,
                            value.financial_obligations_preserved))
            ):
                raise ValueError("Protected intent differs from its finite owner policy")
            self.reader._verify_legacy_source(approved, legacy)

    def approve(self, binding, review, manifest):
        # Acquisition repeats independent source/native reads; a review record
        # cannot extend the finite signature's time or exclude a newly changed writer.
        self.classification_artifact = review.owner_evidence.evidence_artifact
        proof = self.classify(binding, review.legacy, manifest)
        if proof != review.owner_evidence:
            raise ValueError("Current maintenance classification differs from exact review")
        return MaintenancePermit(
            scope_ref=proof.scope_ref, owner_ref=proof.owner_ref, owner_grant_ref=proof.owner_grant_ref,
            infrastructure_binding=proof.infrastructure_binding, manifest_digest=proof.manifest_digest,
            legacy_snapshot_digest=proof.legacy_snapshot_digest,
            participating_bindings=proof.participating_bindings, inventory_digest=proof.inventory_digest,
            protected_participants=proof.protected_participants,
            inventory_complete=proof.inventory_complete, owner_authority_current=proof.owner_authority_current,
            participating_writers_excluded=proof.participating_writers_excluded,
            source_digest=proof.source_digest, current_configuration_digest=proof.before_configuration_digest,
            evidence_artifact=proof.evidence_artifact, read_set=proof.read_set,
            not_before=proof.not_before, expires_at=proof.permission_expires_at,
        )

    def continue_hold(self, binding, review, hold, status, fence):
        approved_continuation = self._continuation_policy(binding, hold)
        statement, proof = self._statement(binding, self.continuation_artifact, "continuation")
        before, classification = self._statement(
            binding, review.owner_evidence.evidence_artifact, "classification")
        if classification != review.owner_evidence:
            raise ValueError("Original independently signed maintenance classification changed")
        if (
            proof.continuation_policy_ref != approved_continuation.policy_ref
            or proof.continuation_policy_digest != content_digest(approved_continuation)
            or proof.hold_ref != hold.ref or proof.hold_digest != hold.hold_digest
            or proof.review_ref != review.ref or proof.review_digest != review.review_digest
            or proof.hold_status_revision != status.revision
            or proof.hold_status_digest != content_digest(status)
            or proof.infrastructure_fence_ref != hold.infrastructure_fence_ref
            or proof.infrastructure_fence_revision != fence.revision
            or proof.infrastructure_fence_digest != content_digest(fence)
            or proof.target_epoch != hold.target_epoch
            or proof.legacy_snapshot_digest != review.legacy.digest
            or proof.manifest_digest != content_digest(hold.manifest)
            or proof.inventory_digest != classification.inventory_digest
            or proof.participating_bindings != classification.participating_bindings
            or proof.protected_participants != classification.protected_participants
            or proof.participant_fences != hold.participant_fences
            or proof.before_configuration_digest != hold.manifest.before_configuration_digest
            or proof.expected_configuration_digest != hold.manifest.expected_configuration_digest
            or proof.expected_source_digest != hold.manifest.expected_source_digest
            or proof.invariant_digest != hold.manifest.invariant_digest
            or any(statement.native_read_digests[pin.ref] != before.native_read_digests[pin.ref]
                   for pin in self.policy.read_pins if pin.purpose == "legacy-financial-obligation")
        ):
            raise ValueError("Continuation differs from original held scope, inventory or obligations")
        self.reader._verify_legacy_source(self.policy, review.legacy)
        self._protected_sources(classification)
        self._current(binding, statement, proof, configuration_digest=proof.configuration_digest)
        if self._continuation_policy(binding, hold) != approved_continuation:
            raise ValueError("Current installed continuation approval changed during verification")
        return proof

    def _continuation_policy(self, binding, hold):
        approved = self.composition.entry(binding)["approved"]
        values = tuple(value for value in approved.maintenance_continuation_policies
                       if value.policy_ref == self.continuation_policy_ref)
        if len(values) != 1:
            raise ValueError("Exact additional installed continuation approval is required")
        value = values[0]
        if (
            value.maintenance_policy_ref != self.policy.policy_ref
            or value.maintenance_policy_digest != content_digest(self.policy)
            or value.hold_ref != hold.ref or value.hold_digest != hold.hold_digest
            or value.manifest_digest != content_digest(hold.manifest)
        ):
            raise ValueError("Installed continuation approval differs from the exact held manifest")
        return value

    def verify(self, binding, review, hold, status, fence):
        statement, proof = self._statement(binding, self.release_artifact, "release")
        before, classification = self._statement(
            binding, review.owner_evidence.evidence_artifact, "classification")
        if classification != review.owner_evidence:
            raise ValueError("Original independently signed maintenance classification changed")
        if (
            proof.hold_ref != hold.ref or proof.hold_digest != hold.hold_digest
            or proof.hold_status_revision != status.revision
            or proof.infrastructure_fence_revision != fence.revision
            or proof.legacy_snapshot_digest != review.legacy.digest
            or proof.manifest_digest != content_digest(hold.manifest)
            or proof.inventory_digest != classification.inventory_digest
            or proof.source_digest != hold.manifest.expected_source_digest
            or proof.configuration_digest != hold.manifest.expected_configuration_digest
            or proof.invariant_digest != hold.manifest.invariant_digest
            or not CoordinationMaintenanceService._protected_release_matches(
                proof, classification.protected_participants)
            or any(statement.native_read_digests[pin.ref] != before.native_read_digests[pin.ref]
                   for pin in self.policy.read_pins if pin.purpose == "legacy-financial-obligation")
        ):
            raise ValueError("Release differs from exact held resources, approved outcome or old obligations")
        self.reader._verify_legacy_source(self.policy, review.legacy)
        self._protected_sources(classification)
        self._current(binding, statement, proof, configuration_digest=proof.configuration_digest)
        return proof
