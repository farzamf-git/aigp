"""Finite maintenance-only classification; never an acceptance authorization."""

from __future__ import annotations

from typing import Literal

from pydantic import AwareDatetime, Field, StrictBool, model_serializer, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationBinding,
    CoordinationMaintenanceManifest,
    CoordinationRecordFence,
    LegacyCoordinationSnapshot,
)
from aigp_console_api.onboarding_contracts import (
    ArtifactRef,
    Digest,
    ModelHeader,
    ReadSetSubject,
    content_digest,
)


class MaintenanceReviewPayload(ImmutableSchema):
    legacy_operation_ref: Reference
    legacy_effect_ref: Reference
    legacy_target_identity: Reference
    legacy_scope_ref: Reference | None = None
    manifest: CoordinationMaintenanceManifest


class ProtectedMaintenanceParticipant(ImmutableSchema):
    """Owner-classified unresolved intent preserved through maintenance."""

    acceptance_binding: CoordinationBinding
    legacy: LegacyCoordinationSnapshot
    legacy_source_digest: Digest
    legacy_source_artifact: ArtifactRef
    effect_class: Literal["bounded-read-only-application-acceptance"]
    original_outcome: Literal["unresolved"]
    classification_verified: StrictBool
    dispatch_excluded: StrictBool
    financial_obligations_preserved: StrictBool

    @model_validator(mode="after")
    def exact_participant(self):
        if (
            self.acceptance_binding.domain != "application-acceptance"
            or self.legacy.legacy_scope_ref != self.acceptance_binding.scope_ref
            or self.legacy.legacy_target_identity != self.acceptance_binding.identity
        ):
            raise ValueError("Protected intent must own the exact acceptance identity and scope")
        return self


def validate_protected_inventory(participants, protected):
    identities = tuple(value.acceptance_binding.identity for value in protected)
    if len(set(identities)) != len(identities):
        raise ValueError("Protected maintenance inventory cannot repeat a participant")
    for value in protected:
        if value.acceptance_binding not in participants:
            raise ValueError("Protected intent must belong to the complete owner inventory")


class MaintenanceClassification(ImmutableSchema):
    """Independent owner result over the exact BEFORE and approved AFTER state."""

    scope_ref: Reference
    legacy_snapshot_digest: Digest
    legacy_source_digest: Digest
    legacy_source_artifact: ArtifactRef
    infrastructure_binding: CoordinationBinding
    effect_class: Literal["bounded-read-only-application-acceptance"]
    original_outcome: Literal["unresolved"]
    owner_ref: Reference
    owner_grant_ref: Reference
    source_digest: Digest
    before_configuration_digest: Digest
    expected_configuration_digest: Digest
    expected_source_digest: Digest
    invariant_digest: Digest
    manifest_digest: Digest
    participating_bindings: tuple[CoordinationBinding, ...] = Field(min_length=1, max_length=64)
    protected_participants: tuple[ProtectedMaintenanceParticipant, ...] = Field(
        default=(), max_length=8)
    inventory_digest: Digest
    inventory_complete: StrictBool
    classification_verified: StrictBool
    old_dispatch_excluded: StrictBool
    participating_writers_excluded: StrictBool
    legacy_records_preserved: StrictBool
    financial_obligations_preserved: StrictBool
    owner_authority_current: StrictBool
    evidence_artifact: ArtifactRef
    read_set: tuple[ReadSetSubject, ...] = Field(min_length=1, max_length=32)
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    not_before: AwareDatetime
    permission_expires_at: AwareDatetime

    @property
    def current_configuration_digest(self):
        return self.before_configuration_digest

    @model_serializer(mode="wrap")
    def preserve_unprotected_wire(self, serializer):
        values = serializer(self)
        if not self.protected_participants:
            values.pop("protected_participants", None)
        return values

    @model_validator(mode="after")
    def exact_maintenance_classification(self):
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Maintenance classification requires shared infrastructure")
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= 300:
            raise ValueError("Maintenance classification is fresh for at most five minutes")
        if not 0 < (self.permission_expires_at - self.not_before).total_seconds() <= 900:
            raise ValueError("Maintenance permission expires within fifteen minutes")
        identities = tuple(binding.identity for binding in self.participating_bindings)
        if len(set(identities)) != len(identities):
            raise ValueError("Maintenance owner inventory requires unique writer identities")
        if self.inventory_digest != content_digest(self.participating_bindings):
            raise ValueError("Maintenance writer inventory differs from its immutable digest")
        validate_protected_inventory(self.participating_bindings, self.protected_participants)
        for binding in self.participating_bindings:
            if (
                binding.domain != "application-acceptance"
                or binding.security_domain_ref != self.infrastructure_binding.security_domain_ref
                or binding.shared_resource_ref != self.infrastructure_binding.shared_resource_ref
            ):
                raise ValueError("Every maintenance participant must share exact resource ownership")
        if len({subject.subject_ref for subject in self.read_set}) != len(self.read_set):
            raise ValueError("Maintenance evidence cannot repeat read subjects")
        return self


class MaintenanceReview(ModelHeader):
    """A separate sidecar namespace that acceptance loaders never resolve."""

    phase: Literal["shared-maintenance-only"] = "shared-maintenance-only"
    legacy: LegacyCoordinationSnapshot
    manifest: CoordinationMaintenanceManifest
    owner_evidence: MaintenanceClassification
    infrastructure_fence: CoordinationRecordFence | None = None
    review_digest: Digest

    def content(self):
        return self.model_dump(mode="json", exclude={"review_digest"})

