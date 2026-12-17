"""Reciprocal owner maintenance holds; no provider calls or automatic releases.

The installed owner supplies the complete participating-writer inventory and
finite permission. Acquisition and acceptance both check the same target keys,
so only one can claim intent. Expiry never clears a maintenance hold: release
requires a new, current owner verification of the actual provider outcome.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import AwareDatetime, Field, StrictBool, model_serializer, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationBinding,
    CoordinationMaintenanceManifest,
    CoordinationRecordFence,
    fresh,
)
from aigp_console_api.onboarding.maintenance_review_contracts import (
    ProtectedMaintenanceParticipant,
    validate_protected_inventory,
)
from aigp_console_api.onboarding.service import header, invalid, new_ref
from aigp_console_api.onboarding_contracts import (
    ArtifactRef,
    Digest,
    ModelHeader,
    PositiveRevision,
    ReadSetSubject,
    TargetFence,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write

HOLD_KIND = "coordination-maintenance-hold"
STATUS_KIND = "coordination-maintenance-status"
RELEASE_KIND = "coordination-maintenance-release"
CONTINUATION_KIND = "coordination-maintenance-continuation"
ACTOR = "service:aigp-coordination-maintenance"
ReviewKind = Literal["coordination-review", "coordination-maintenance-review"]


class MaintenancePermit(ImmutableSchema):
    """Trusted owner result, never a browser-submitted authorization."""

    scope_ref: Reference
    owner_ref: Reference
    owner_grant_ref: Reference
    infrastructure_binding: CoordinationBinding
    manifest_digest: Digest
    legacy_snapshot_digest: Digest
    participating_bindings: tuple[CoordinationBinding, ...] = Field(min_length=1, max_length=64)
    protected_participants: tuple[ProtectedMaintenanceParticipant, ...] = Field(
        default=(), max_length=8)
    inventory_digest: Digest
    inventory_complete: StrictBool
    owner_authority_current: StrictBool
    participating_writers_excluded: StrictBool
    source_digest: Digest
    current_configuration_digest: Digest
    evidence_artifact: ArtifactRef
    read_set: tuple[ReadSetSubject, ...] = Field(min_length=1, max_length=32)
    not_before: AwareDatetime
    expires_at: AwareDatetime

    @model_serializer(mode="wrap")
    def preserve_unprotected_wire(self, serializer):
        values = serializer(self)
        if not self.protected_participants:
            values.pop("protected_participants", None)
        return values

    @model_validator(mode="after")
    def bounded_owner_inventory(self):
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Maintenance permission requires shared infrastructure")
        identities = tuple(value.identity for value in self.participating_bindings)
        if len(set(identities)) != len(identities):
            raise ValueError("Participating acceptance inventory must contain unique identities")
        for binding in self.participating_bindings:
            if (
                binding.domain != "application-acceptance"
                or binding.security_domain_ref != self.infrastructure_binding.security_domain_ref
                or binding.shared_resource_ref != self.infrastructure_binding.shared_resource_ref
            ):
                raise ValueError("Every participating writer must share the exact owner resource")
        if self.inventory_digest != content_digest(self.participating_bindings):
            raise ValueError("Owner inventory digest differs from its exact ordered bindings")
        validate_protected_inventory(self.participating_bindings, self.protected_participants)
        if not 0 < (self.expires_at - self.not_before).total_seconds() <= 900:
            raise ValueError("Maintenance permission must be finite within fifteen minutes")
        if len({subject.subject_ref for subject in self.read_set}) != len(self.read_set):
            raise ValueError("Owner read-set must not repeat subjects")
        return self


class MaintenanceHold(ModelHeader):
    review_ref: Reference
    review_kind: ReviewKind = "coordination-review"
    review_digest: Digest
    manifest: CoordinationMaintenanceManifest
    permit: MaintenancePermit
    participant_fences: tuple[CoordinationRecordFence | None, ...]
    infrastructure_fence_ref: Reference
    infrastructure_fence_revision: PositiveRevision
    target_epoch: PositiveRevision
    hold_digest: Digest

    @model_validator(mode="after")
    def exact_inventory(self):
        if len(self.participant_fences) != len(self.permit.participating_bindings):
            raise ValueError("Hold must preserve every owner-approved participant fence")
        return self

    @model_serializer(mode="wrap")
    def preserve_regular_review_wire(self, serializer):
        values = serializer(self)
        if self.review_kind == "coordination-review":
            values.pop("review_kind", None)
        return values

    def content(self):
        return self.model_dump(mode="json", exclude={"hold_digest"})


class MaintenanceHoldStatus(ModelHeader):
    hold_ref: Reference
    hold_digest: Digest
    state: Literal["held", "released"] = "held"
    release_ref: Reference | None = None


class MaintenanceOwnerVerification(ImmutableSchema):
    """Independent current owner read-back and a fresh release permission."""

    scope_ref: Reference
    hold_ref: Reference
    hold_digest: Digest
    hold_status_revision: PositiveRevision
    infrastructure_fence_revision: PositiveRevision
    manifest_digest: Digest
    legacy_snapshot_digest: Digest
    inventory_digest: Digest
    protected_inventory_digest: Digest | None = None
    protected_records_preserved: StrictBool | None = None
    infrastructure_binding: CoordinationBinding
    owner_ref: Reference
    owner_grant_ref: Reference
    source_digest: Digest
    configuration_digest: Digest
    invariant_digest: Digest
    provider_readback_verified: StrictBool
    owner_authority_current: StrictBool
    participating_writers_excluded: StrictBool
    legacy_records_preserved: StrictBool
    financial_obligations_preserved: StrictBool
    evidence_artifact: ArtifactRef
    read_set: tuple[ReadSetSubject, ...] = Field(min_length=1, max_length=32)
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    not_before: AwareDatetime
    permission_expires_at: AwareDatetime

    @model_serializer(mode="wrap")
    def preserve_unprotected_wire(self, serializer):
        values = serializer(self)
        if self.protected_inventory_digest is None:
            values.pop("protected_inventory_digest", None)
        if self.protected_records_preserved is None:
            values.pop("protected_records_preserved", None)
        return values

    @model_validator(mode="after")
    def finite_verification(self):
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Release verification requires shared infrastructure")
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= 300:
            raise ValueError("Provider verification must be bounded to five minutes")
        if not 0 < (self.permission_expires_at - self.not_before).total_seconds() <= 900:
            raise ValueError("Release permission must be bounded to fifteen minutes")
        if len({subject.subject_ref for subject in self.read_set}) != len(self.read_set):
            raise ValueError("Release read-set must not repeat subjects")
        return self


class MaintenanceRelease(ModelHeader):
    hold_ref: Reference
    hold_digest: Digest
    verification: MaintenanceOwnerVerification
    released_infrastructure_revision: PositiveRevision


class MaintenanceContinuationVerification(ImmutableSchema):
    """Fresh finite authority for the same held scope, not final completion."""

    scope_ref: Reference
    continuation_policy_ref: Reference
    continuation_policy_digest: Digest
    hold_ref: Reference
    hold_digest: Digest
    review_ref: Reference
    review_digest: Digest
    hold_status_revision: PositiveRevision
    hold_status_digest: Digest
    infrastructure_fence_ref: Reference
    infrastructure_fence_revision: PositiveRevision
    infrastructure_fence_digest: Digest
    target_epoch: PositiveRevision
    manifest_digest: Digest
    legacy_snapshot_digest: Digest
    infrastructure_binding: CoordinationBinding
    owner_ref: Reference
    owner_grant_ref: Reference
    participating_bindings: tuple[CoordinationBinding, ...] = Field(min_length=1, max_length=64)
    participant_fences: tuple[CoordinationRecordFence | None, ...] = Field(max_length=64)
    protected_participants: tuple[ProtectedMaintenanceParticipant, ...] = Field(
        default=(), max_length=8)
    inventory_digest: Digest
    invariant_digest: Digest
    before_configuration_digest: Digest
    expected_configuration_digest: Digest
    expected_source_digest: Digest
    # These are the independently verified actual partial state. They need not
    # equal the final digests, and never satisfy a final release verification.
    source_digest: Digest
    configuration_digest: Digest
    inventory_complete: StrictBool
    provider_readback_verified: StrictBool
    owner_authority_current: StrictBool
    old_dispatch_excluded: StrictBool
    participating_writers_excluded: StrictBool
    legacy_records_preserved: StrictBool
    financial_obligations_preserved: StrictBool
    evidence_artifact: ArtifactRef
    read_set: tuple[ReadSetSubject, ...] = Field(min_length=1, max_length=32)
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    not_before: AwareDatetime
    permission_expires_at: AwareDatetime

    @model_validator(mode="after")
    def finite_held_inventory(self):
        if self.infrastructure_binding.domain != "shared-infrastructure":
            raise ValueError("Continuation requires exact shared infrastructure")
        identities = tuple(value.identity for value in self.participating_bindings)
        if len(set(identities)) != len(identities):
            raise ValueError("Continuation must not repeat participating writers")
        for binding in self.participating_bindings:
            if (
                binding.domain != "application-acceptance"
                or binding.security_domain_ref != self.infrastructure_binding.security_domain_ref
                or binding.shared_resource_ref != self.infrastructure_binding.shared_resource_ref
            ):
                raise ValueError("Continuation writers must share the exact owner resource")
        if (
            self.inventory_digest != content_digest(self.participating_bindings)
            or len(self.participant_fences) != len(self.participating_bindings)
        ):
            raise ValueError("Continuation must preserve the complete ordered writer inventory")
        validate_protected_inventory(self.participating_bindings, self.protected_participants)
        if not 0 < (self.expires_at - self.observed_at).total_seconds() <= 300:
            raise ValueError("Continuation verification must be bounded to five minutes")
        if not 0 < (self.permission_expires_at - self.not_before).total_seconds() <= 900:
            raise ValueError("Continuation permission must be bounded to fifteen minutes")
        if len({subject.subject_ref for subject in self.read_set}) != len(self.read_set):
            raise ValueError("Continuation read-set must not repeat subjects")
        return self


class MaintenanceContinuation(ModelHeader):
    """Append-only independent permission; the original hold remains immutable."""

    hold_ref: Reference
    hold_digest: Digest
    verification: MaintenanceContinuationVerification
    continuation_digest: Digest

    @model_validator(mode="after")
    def exact_hold(self):
        if (
            self.scope_ref != self.verification.scope_ref
            or self.hold_ref != self.verification.hold_ref
            or self.hold_digest != self.verification.hold_digest
        ):
            raise ValueError("Continuation record must bind its exact verified hold")
        return self

    def content(self):
        return self.model_dump(mode="json", exclude={"continuation_digest"})


class MaintenanceOwnerPort(Protocol):
    def approve(self, binding, review, manifest) -> MaintenancePermit: ...
    def verify(self, binding, review, hold, status, fence) -> MaintenanceOwnerVerification: ...
    def continue_hold(
        self, binding, review, hold, status, fence,
    ) -> MaintenanceContinuationVerification: ...


class CoordinationMaintenanceService:
    """Internal installed-owner seam; intentionally not an HTTP mutation API."""

    def __init__(self, coordination, *, owner_port: MaintenanceOwnerPort | None = None,
                 clock=None):
        self.coordination = coordination
        self.service = coordination.service
        self.repository = coordination.repository
        self.owner_port = owner_port
        self.clock = clock or (lambda: datetime.now(UTC))

    def _now(self):
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise invalid("Maintenance requires a trusted aware clock.", status=503)
        return value.astimezone(UTC)

    def _owner(self, name, model, *args):
        method = None if self.owner_port is None else getattr(self.owner_port, name, None)
        if not callable(method):
            raise invalid("A trusted maintenance owner is required.",
                          "maintenance_owner_unavailable", 503)
        try:
            value = method(*args)
            # Revalidate even preconstructed/model_copy owner values: a trusted
            # port does not grant permission to bypass closed StrictBool checks.
            if isinstance(value, model):
                value = value.model_dump(mode="json", warnings=False)
            return model.model_validate(value)
        except Exception:
            raise invalid("Current maintenance owner evidence is unavailable.",
                          "maintenance_owner_unavailable", 503) from None

    @staticmethod
    def _status_ref(hold_ref):
        return "maintenance-status:" + content_digest(hold_ref).removeprefix("sha256:")

    def _participant_fences(self, bindings, protected=()):
        approved = {value.acceptance_binding.identity: value for value in protected}
        values = []
        for binding in bindings:
            ref = target_fence_ref(binding.identity)
            fence = self.repository.get(TARGET_SCOPE, "target", ref, TargetFence)
            if fence is None:
                if binding.identity in approved:
                    raise invalid("Protected unresolved participant fence is missing.",
                                  "maintenance_writer_conflict", 409)
                values.append(None)
                continue
            if fence.scope_ref != TARGET_SCOPE or fence.ref != ref:
                raise invalid("Participant fence metadata escapes its canonical key.", status=409)
            record = CoordinationRecordFence(
                scope_ref=TARGET_SCOPE, kind="target", ref=ref,
                revision=fence.revision, digest=content_digest(fence),
            )
            participant = approved.get(binding.identity)
            if participant is not None:
                exact = tuple(value for value in participant.legacy.records
                              if value.kind == "target")
                if (
                    exact != (record,) or not fence.unresolved
                    or fence.operation_ref != participant.legacy.operation_ref
                    or fence.effect_ref != participant.legacy.effect_ref
                    or fence.epoch != participant.legacy.legacy_epoch
                ):
                    raise invalid("Protected unresolved participant fence changed.",
                                  "maintenance_writer_conflict", 409)
            elif fence.unresolved or fence.operation_ref is not None or fence.effect_ref is not None:
                raise invalid("A participating acceptance writer still owns dispatch intent.",
                              "maintenance_writer_conflict", 409)
            values.append(record)
        return tuple(values)

    @staticmethod
    def _participant_checks(bindings, fences):
        return tuple(Check(
            TARGET_SCOPE, "target", target_fence_ref(binding.identity),
            None if fence is None else fence.revision,
        ) for binding, fence in zip(bindings, fences, strict=True))

    @staticmethod
    def _bounded_actions(actions, *, reserve=0):
        from aigp_console_api.onboarding.maintenance_review import exact_atomic_actions
        return exact_atomic_actions(actions, maximum=100 - reserve)

    def _protected_checks(self, binding, protected):
        from aigp_console_api.onboarding.maintenance_review import protected_preservation_checks
        return protected_preservation_checks(self.coordination, binding, protected)

    def preservation_checks(self, binding, review):
        """Exact old/current subjects for maintenance and downstream owner CAS."""
        protected = getattr(review.owner_evidence, "protected_participants", ())
        return self._bounded_actions((
            *self.coordination._preservation_checks(binding, review),
            *self._protected_checks(binding, protected),
        ))

    @staticmethod
    def _protected_release_matches(proof, protected):
        if protected:
            return (
                proof.protected_inventory_digest == content_digest(protected)
                and proof.protected_records_preserved is True
            )
        return proof.protected_inventory_digest is None and proof.protected_records_preserved is None

    def _permission_fresh(self, permit):
        if not permit.not_before <= self._now() < permit.expires_at:
            raise invalid("Maintenance owner permission is expired or not current.",
                          "maintenance_permission_expired", 409)

    def _review(self, binding, ref, kind):
        if kind == "coordination-review":
            return self.coordination._review(binding, ref)
        if kind != "coordination-maintenance-review":
            raise invalid("Maintenance requires an exact approved review namespace.", status=409)
        from aigp_console_api.onboarding.maintenance_review import MaintenanceReviewService
        return MaintenanceReviewService(self.coordination, clock=self.clock)._review(binding, ref)

    def acquire(self, binding, review_ref, manifest, *, review_kind: ReviewKind = "coordination-review",
                commit=None):
        self.coordination._scope(binding)
        review = self._review(binding, review_ref, review_kind)
        if isinstance(manifest, CoordinationMaintenanceManifest):
            manifest = manifest.model_dump(mode="json", warnings=False)
        manifest = CoordinationMaintenanceManifest.model_validate(manifest)
        if (
            manifest.infrastructure_binding != review.owner_evidence.infrastructure_binding
            or manifest.legacy_snapshot_digest != review.legacy.digest
            or manifest.before_configuration_digest
            != review.owner_evidence.current_configuration_digest
        ):
            raise invalid("Maintenance manifest differs from its exact owner review.",
                          "maintenance_manifest_mismatch", 409)
        maintenance_only = review_kind == "coordination-maintenance-review"
        if maintenance_only and (
            review.manifest != manifest or manifest.expected_source_digest is None
        ):
            raise invalid("Maintenance-only permission requires its exact manifest and final source.",
                          "maintenance_manifest_mismatch", 409)
        permit = self._owner("approve", MaintenancePermit, binding, review, manifest)
        if (
            permit.scope_ref != binding.scope_ref
            or permit.owner_ref != review.owner_evidence.owner_ref
            or permit.infrastructure_binding != manifest.infrastructure_binding
            or permit.manifest_digest != content_digest(manifest)
            or permit.legacy_snapshot_digest != review.legacy.digest
            or permit.source_digest != review.owner_evidence.source_digest
            or permit.current_configuration_digest != manifest.before_configuration_digest
            or (
                not maintenance_only
                and review.owner_evidence.acceptance_binding not in permit.participating_bindings
            )
            or not all((permit.inventory_complete, permit.owner_authority_current,
                        permit.participating_writers_excluded))
        ):
            raise invalid("Maintenance requires the exact complete owner permission.",
                          "maintenance_owner_ineligible", 409)
        if maintenance_only and (
            permit.participating_bindings != review.owner_evidence.participating_bindings
            or permit.inventory_digest != review.owner_evidence.inventory_digest
            or not review.owner_evidence.inventory_complete
            or permit.owner_grant_ref != review.owner_evidence.owner_grant_ref
            or permit.not_before < review.owner_evidence.not_before
            or permit.expires_at > review.owner_evidence.permission_expires_at
            or permit.protected_participants != review.owner_evidence.protected_participants
        ):
            raise invalid("Maintenance permission changed the independently classified writer inventory.",
                          "maintenance_owner_ineligible", 409)
        if not maintenance_only and permit.protected_participants:
            raise invalid("Protected unresolved intent requires a maintenance-only owner review.",
                          "maintenance_owner_ineligible", 409)
        self.repository.get_artifact(binding.scope_ref, manifest.manifest_artifact)
        self.repository.get_artifact(binding.scope_ref, permit.evidence_artifact)
        if maintenance_only:
            self.service.assert_read_set(binding, review.owner_evidence.read_set)
        self.service.assert_read_set(binding, permit.read_set)
        protected_checks = self._protected_checks(binding, permit.protected_participants)
        participants = self._participant_fences(
            permit.participating_bindings, permit.protected_participants)
        fence_ref = target_fence_ref(manifest.infrastructure_binding.identity)
        before = self.repository.get(TARGET_SCOPE, "target", fence_ref, TargetFence)
        if before is not None and (
            before.unresolved or before.operation_ref is not None or before.effect_ref is not None
        ):
            raise invalid("Infrastructure already has a maintenance owner.",
                          "maintenance_hold_conflict", 409)
        if maintenance_only:
            classified = review.infrastructure_fence
            actual = None if before is None else CoordinationRecordFence(
                scope_ref=TARGET_SCOPE, kind="target", ref=before.ref,
                revision=before.revision, digest=content_digest(before),
            )
            if actual != classified:
                raise invalid("Infrastructure changed after maintenance-only classification.",
                              "maintenance_hold_conflict", 409)
        now = self._now()
        ref = new_ref("coordination-maintenance-hold")
        epoch = 1 if before is None else before.epoch + 1
        fence = (
            TargetFence(**header(fence_ref, TARGET_SCOPE, ACTOR, now=now),
                        target_binding_ref=manifest.infrastructure_binding.shared_resource_ref,
                        epoch=epoch, operation_ref=ref, effect_ref="maintenance-effect:" + ref,
                        unresolved=True)
            if before is None else
            changed(before, ACTOR, epoch=epoch, operation_ref=ref,
                    effect_ref="maintenance-effect:" + ref, unresolved=True)
        )
        values = dict(
            **header(ref, binding.scope_ref, ACTOR, now=now),
            review_ref=review.ref, review_kind=review_kind,
            review_digest=review.review_digest, manifest=manifest,
            permit=permit, participant_fences=participants,
            infrastructure_fence_ref=fence_ref, infrastructure_fence_revision=fence.revision,
            target_epoch=epoch,
        )
        provisional = MaintenanceHold(**values, hold_digest="sha256:" + "0" * 64)
        hold = MaintenanceHold(**values, hold_digest=content_digest(provisional.content()))
        status = MaintenanceHoldStatus(
            **header(self._status_ref(ref), binding.scope_ref, ACTOR, now=now),
            hold_ref=ref, hold_digest=hold.hold_digest,
        )
        actions = self._bounded_actions((
            *self.coordination._preservation_checks(binding, review),
            *protected_checks,
            Check(binding.scope_ref, review_kind, review.ref, review.revision),
            *self._participant_checks(permit.participating_bindings, participants),
            Write(TARGET_SCOPE, "target", fence_ref, fence,
                  None if before is None else before.revision),
            Write(binding.scope_ref, HOLD_KIND, ref, hold),
            Write(binding.scope_ref, STATUS_KIND, status.ref, status),
        ), reserve=int(commit is not None))
        # All owner/provider/read-set work precedes the final clock checks.
        if not fresh(review.owner_evidence.observed_at, review.owner_evidence.expires_at, self._now()):
            raise invalid("Maintenance classification review is stale.", status=409)
        if maintenance_only and not (
            review.owner_evidence.not_before <= self._now()
            < review.owner_evidence.permission_expires_at
        ):
            raise invalid("Maintenance classification permission expired before acquisition.", status=409)
        self._permission_fresh(permit)
        if commit is None:
            self.repository.transaction(actions)
        else:
            commit(actions, hold)
        return hold

    def continue_hold(self, binding, hold_ref, *, commit=None):
        """Issue new bounded permission without changing hold, status or fences."""
        self.coordination._scope(binding)
        hold = self.coordination._record(binding.scope_ref, HOLD_KIND, hold_ref, MaintenanceHold)
        if (
            hold.hold_digest != content_digest(hold.content())
            or hold.review_kind != "coordination-maintenance-review"
        ):
            raise invalid("Continuation requires the exact immutable maintenance-only hold.",
                          "maintenance_continuation_ineligible", 409)
        review = self._review(binding, hold.review_ref, hold.review_kind)
        if (
            review.review_digest != hold.review_digest
            or review.legacy.digest != hold.manifest.legacy_snapshot_digest
        ):
            raise invalid("Continuation differs from the preserved original owner review.", status=409)
        status = self.coordination._record(
            binding.scope_ref, STATUS_KIND, self._status_ref(hold.ref), MaintenanceHoldStatus)
        fence = self.coordination._record(
            TARGET_SCOPE, "target", hold.infrastructure_fence_ref, TargetFence)
        if (
            status.hold_ref != hold.ref or status.hold_digest != hold.hold_digest
            or status.state != "held" or status.release_ref is not None
            or fence.operation_ref != hold.ref or fence.effect_ref != "maintenance-effect:" + hold.ref
            or not fence.unresolved or fence.epoch != hold.target_epoch
            or fence.revision != hold.infrastructure_fence_revision
            or fence.target_binding_ref != hold.manifest.infrastructure_binding.shared_resource_ref
        ):
            raise invalid("Continuation requires the exact current held infrastructure.",
                          "maintenance_hold_conflict", 409)
        proof = self._owner(
            "continue_hold", MaintenanceContinuationVerification, binding, review, hold, status, fence)
        if (
            proof.scope_ref != binding.scope_ref
            or proof.hold_ref != hold.ref or proof.hold_digest != hold.hold_digest
            or proof.review_ref != hold.review_ref or proof.review_digest != hold.review_digest
            or proof.hold_status_revision != status.revision
            or proof.hold_status_digest != content_digest(status)
            or proof.infrastructure_fence_ref != hold.infrastructure_fence_ref
            or proof.infrastructure_fence_revision != fence.revision
            or proof.infrastructure_fence_digest != content_digest(fence)
            or proof.target_epoch != hold.target_epoch
            or proof.manifest_digest != content_digest(hold.manifest)
            or proof.legacy_snapshot_digest != review.legacy.digest
            or proof.infrastructure_binding != hold.manifest.infrastructure_binding
            or proof.owner_ref != hold.permit.owner_ref
            or proof.participating_bindings != hold.permit.participating_bindings
            or proof.participant_fences != hold.participant_fences
            or proof.protected_participants != hold.permit.protected_participants
            or proof.inventory_digest != hold.permit.inventory_digest
            or proof.invariant_digest != hold.manifest.invariant_digest
            or proof.before_configuration_digest != hold.manifest.before_configuration_digest
            or proof.expected_configuration_digest != hold.manifest.expected_configuration_digest
            or proof.expected_source_digest != hold.manifest.expected_source_digest
            or not all((
                proof.inventory_complete, proof.provider_readback_verified,
                proof.owner_authority_current, proof.old_dispatch_excluded,
                proof.participating_writers_excluded, proof.legacy_records_preserved,
                proof.financial_obligations_preserved,
            ))
        ):
            raise invalid("Continuation lacks exact independent held-scope permission.",
                          "maintenance_continuation_ineligible", 409)
        self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact)
        self.service.assert_read_set(binding, proof.read_set)
        protected_checks = self._protected_checks(binding, hold.permit.protected_participants)
        current_participants = self._participant_fences(
            hold.permit.participating_bindings, hold.permit.protected_participants)
        if current_participants != hold.participant_fences:
            raise invalid("Participating writer inventory changed while maintenance held dispatch.",
                          "maintenance_writer_conflict", 409)
        values = dict(
            **header(new_ref(CONTINUATION_KIND), binding.scope_ref, ACTOR, now=self._now()),
            hold_ref=hold.ref, hold_digest=hold.hold_digest, verification=proof,
        )
        provisional = MaintenanceContinuation(
            **values, continuation_digest="sha256:" + "0" * 64)
        continuation = MaintenanceContinuation(
            **values, continuation_digest=content_digest(provisional.content()))
        actions = self._bounded_actions((
            *self.coordination._preservation_checks(binding, review),
            *protected_checks,
            Check(binding.scope_ref, hold.review_kind, review.ref, review.revision),
            Check(binding.scope_ref, HOLD_KIND, hold.ref, hold.revision),
            Check(binding.scope_ref, STATUS_KIND, status.ref, status.revision),
            Check(TARGET_SCOPE, "target", fence.ref, fence.revision),
            *self._participant_checks(hold.permit.participating_bindings, current_participants),
            Write(binding.scope_ref, CONTINUATION_KIND, continuation.ref, continuation),
        ), reserve=int(commit is not None))
        now = self._now()
        if (
            not fresh(proof.observed_at, proof.expires_at, now)
            or not proof.not_before <= now < proof.permission_expires_at
        ):
            raise invalid("Fresh independent continuation permission is required.",
                          "maintenance_permission_expired", 409)
        if commit is None:
            self.repository.transaction(actions)
        else:
            commit(actions, continuation)
        return continuation

    def release(self, binding, hold_ref, *, commit=None):
        self.coordination._scope(binding)
        hold = self.coordination._record(binding.scope_ref, HOLD_KIND, hold_ref, MaintenanceHold)
        if hold.hold_digest != content_digest(hold.content()):
            raise invalid("Immutable maintenance hold changed.", status=409)
        review = self._review(binding, hold.review_ref, hold.review_kind)
        if review.review_digest != hold.review_digest or review.legacy.digest != hold.manifest.legacy_snapshot_digest:
            raise invalid("Maintenance hold differs from its preserved owner review.", status=409)
        status = self.coordination._record(
            binding.scope_ref, STATUS_KIND, self._status_ref(hold.ref), MaintenanceHoldStatus)
        fence = self.coordination._record(
            TARGET_SCOPE, "target", hold.infrastructure_fence_ref, TargetFence)
        if (
            status.hold_ref != hold.ref or status.hold_digest != hold.hold_digest
            or status.state != "held" or status.release_ref is not None
            or fence.operation_ref != hold.ref or fence.effect_ref != "maintenance-effect:" + hold.ref
            or not fence.unresolved or fence.epoch != hold.target_epoch
            or fence.revision != hold.infrastructure_fence_revision
            or fence.target_binding_ref != hold.manifest.infrastructure_binding.shared_resource_ref
        ):
            raise invalid("Only the exact current maintenance owner may release this hold.",
                          "maintenance_hold_conflict", 409)
        proof = self._owner(
            "verify", MaintenanceOwnerVerification, binding, review, hold, status, fence)
        if (
            proof.scope_ref != binding.scope_ref or proof.hold_ref != hold.ref
            or proof.hold_digest != hold.hold_digest
            or proof.hold_status_revision != status.revision
            or proof.infrastructure_fence_revision != fence.revision
            or proof.manifest_digest != content_digest(hold.manifest)
            or proof.legacy_snapshot_digest != review.legacy.digest
            or proof.inventory_digest != hold.permit.inventory_digest
            or proof.infrastructure_binding != hold.manifest.infrastructure_binding
            or proof.owner_ref != hold.permit.owner_ref
            or proof.configuration_digest != hold.manifest.expected_configuration_digest
            or (
                hold.manifest.expected_source_digest is not None
                and proof.source_digest != hold.manifest.expected_source_digest
            )
            or proof.invariant_digest != hold.manifest.invariant_digest
            or not self._protected_release_matches(proof, hold.permit.protected_participants)
            or not all((proof.provider_readback_verified, proof.owner_authority_current,
                        proof.participating_writers_excluded, proof.legacy_records_preserved,
                        proof.financial_obligations_preserved))
        ):
            raise invalid("Current provider verification does not permit this exact release.",
                          "maintenance_verification_ineligible", 409)
        self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact)
        self.service.assert_read_set(binding, proof.read_set)
        protected_checks = self._protected_checks(binding, hold.permit.protected_participants)
        current_participants = self._participant_fences(
            hold.permit.participating_bindings, hold.permit.protected_participants)
        if current_participants != hold.participant_fences:
            raise invalid("Participating writer inventory changed while maintenance held dispatch.",
                          "maintenance_writer_conflict", 409)
        released = changed(fence, ACTOR, operation_ref=None, effect_ref=None, unresolved=False)
        release = MaintenanceRelease(
            **header(new_ref("coordination-maintenance-release"), binding.scope_ref, ACTOR,
                     now=self._now()),
            hold_ref=hold.ref, hold_digest=hold.hold_digest, verification=proof,
            released_infrastructure_revision=released.revision,
        )
        new_status = changed(status, ACTOR, state="released", release_ref=release.ref)
        actions = self._bounded_actions((
            *self.coordination._preservation_checks(binding, review),
            *protected_checks,
            Check(binding.scope_ref, hold.review_kind, review.ref, review.revision),
            Check(binding.scope_ref, HOLD_KIND, hold.ref, hold.revision),
            *self._participant_checks(hold.permit.participating_bindings, current_participants),
            Write(TARGET_SCOPE, "target", fence.ref, released, fence.revision),
            Write(binding.scope_ref, STATUS_KIND, status.ref, new_status, status.revision),
            Write(binding.scope_ref, RELEASE_KIND, release.ref, release),
        ), reserve=int(commit is not None))
        now = self._now()
        if (
            not fresh(proof.observed_at, proof.expires_at, now)
            or not proof.not_before <= now < proof.permission_expires_at
        ):
            raise invalid("Fresh independent permission is required; expiry never releases a hold.",
                          "maintenance_permission_expired", 409)
        if commit is None:
            self.repository.transaction(actions)
        else:
            commit(actions, release)
        return release

    def verified_receipt(
        self, binding, ref, *, expected_inventory_digest, expected_source_digest,
        expected_configuration_digest, expected_invariant_digest,
        expected_infrastructure_binding, expected_legacy_snapshot_digest,
    ):
        """Resolve an actual released hold, never accept a signed reference alone.

        Only exact immutable keys are read. The release must have occurred
        within its original verification and permission windows. A later
        maintenance epoch, refreshed status, expired read-set or changed legacy
        record invalidates this receipt. The native owner still verifies fresh
        owner permission and current provider pins independently.
        """
        self.coordination._scope(binding)
        release = self.coordination._record(
            binding.scope_ref, RELEASE_KIND, ref, MaintenanceRelease)
        hold = self.coordination._record(
            binding.scope_ref, HOLD_KIND, release.hold_ref, MaintenanceHold)
        status = self.coordination._record(
            binding.scope_ref, STATUS_KIND, self._status_ref(hold.ref), MaintenanceHoldStatus)
        fence = self.coordination._record(
            TARGET_SCOPE, "target", hold.infrastructure_fence_ref, TargetFence)
        review = self._review(binding, hold.review_ref, hold.review_kind)
        proof = release.verification
        if (
            hold.hold_digest != content_digest(hold.content())
            or release.hold_digest != hold.hold_digest
            or status.hold_ref != hold.ref or status.hold_digest != hold.hold_digest
            or status.state != "released" or status.release_ref != release.ref
            or status.revision != proof.hold_status_revision + 1
            or proof.hold_ref != hold.ref or proof.hold_digest != hold.hold_digest
            or proof.scope_ref != binding.scope_ref
            or proof.manifest_digest != content_digest(hold.manifest)
            or proof.inventory_digest != hold.permit.inventory_digest
            or proof.inventory_digest != expected_inventory_digest
            or proof.source_digest != expected_source_digest
            or (
                hold.manifest.expected_source_digest is not None
                and proof.source_digest != hold.manifest.expected_source_digest
            )
            or proof.configuration_digest != expected_configuration_digest
            or proof.configuration_digest != hold.manifest.expected_configuration_digest
            or proof.invariant_digest != expected_invariant_digest
            or proof.invariant_digest != hold.manifest.invariant_digest
            or proof.legacy_snapshot_digest != expected_legacy_snapshot_digest
            or proof.legacy_snapshot_digest != review.legacy.digest
            or proof.infrastructure_binding != expected_infrastructure_binding
            or proof.infrastructure_binding != hold.manifest.infrastructure_binding
            or hold.review_digest != review.review_digest
            or proof.owner_ref != hold.permit.owner_ref
            or not self._protected_release_matches(proof, hold.permit.protected_participants)
            or not all((proof.provider_readback_verified, proof.owner_authority_current,
                        proof.participating_writers_excluded, proof.legacy_records_preserved,
                        proof.financial_obligations_preserved))
            or fence.ref != target_fence_ref(proof.infrastructure_binding.identity)
            or fence.unresolved or fence.operation_ref is not None or fence.effect_ref is not None
            or fence.epoch != hold.target_epoch
            or fence.revision != release.released_infrastructure_revision
            or release.released_infrastructure_revision != proof.infrastructure_fence_revision + 1
            or fence.target_binding_ref != proof.infrastructure_binding.shared_resource_ref
        ):
            raise invalid("Released maintenance proof differs from current exact ownership.",
                          "maintenance_receipt_ineligible", 409)
        self.coordination._preservation_checks(binding, review)
        self._protected_checks(binding, hold.permit.protected_participants)
        self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact)
        self.service.assert_read_set(binding, proof.read_set)
        now = self._now()
        if (
            not proof.observed_at <= release.created_at < proof.expires_at
            or not proof.not_before <= release.created_at < proof.permission_expires_at
            or release.created_at > now
        ):
            raise invalid("Maintenance release occurred outside its original permission.",
                          status=409)
        return release, fence
