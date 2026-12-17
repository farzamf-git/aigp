"""Owner-reviewed maintenance bootstrap with ordinary scoped atomic persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from aigp_console_api.onboarding.coordination import AUTHORIZE_ACTION
from aigp_console_api.onboarding.coordination_contracts import fresh
from aigp_console_api.onboarding.maintenance_review_contracts import (
    MaintenanceClassification,
    MaintenanceReview,
)
from aigp_console_api.onboarding.service import actor, header, invalid, new_ref
from aigp_console_api.onboarding_contracts import (
    EffectiveBindingSnapshot,
    EnvironmentBinding,
    OnboardingPlan,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write

MAINTENANCE_REVIEW_KIND = "coordination-maintenance-review"
ACTION = "onboarding:coordination:maintenance-review"


def exact_atomic_actions(actions, *, maximum=100):
    """Coalesce identical checks only; conflicting predicates and writes fail."""
    result, seen = [], {}
    for value in actions:
        key = (value.scope_ref, value.kind, value.ref)
        previous = seen.get(key)
        if previous is not None:
            if isinstance(value, Check) and isinstance(previous, Check) and value == previous:
                continue
            raise invalid("Maintenance atomic preconditions overlap.", "maintenance_atomic_limit", 409)
        seen[key] = value
        result.append(value)
    if not 1 <= len(result) <= maximum:
        raise invalid("Maintenance exceeds its single atomic transaction.",
                      "maintenance_atomic_limit", 409)
    return tuple(result)


def protected_preservation_checks(coordination, binding, protected):
    """Load only signed exact keys and preserve unresolved intent without renewal."""
    checks = []
    for value in protected:
        if not all((value.classification_verified, value.dispatch_excluded,
                    value.financial_obligations_preserved)):
            raise invalid("Protected participant lacks independent classification and exclusion.",
                          "maintenance_protected_ineligible", 409)
        legacy = coordination._legacy(
            binding, value.legacy.operation_ref, value.legacy.effect_ref,
            value.acceptance_binding.identity, legacy_scope_ref=value.legacy.legacy_scope_ref)
        if legacy != value.legacy:
            raise invalid("Protected participant records changed.",
                          "maintenance_protected_conflict", 409)
        subjects = tuple(record for record in legacy.records if record.kind == "binding")
        if len(subjects) != 1:
            raise invalid("Protected participant lacks an exact allocation.", status=409)
        allocated = coordination._record(
            subjects[0].scope_ref, "binding", subjects[0].ref, EnvironmentBinding)
        accepted = value.acceptance_binding
        if (
            (allocated.scope_ref, allocated.application_ref, allocated.environment,
             allocated.security_domain_ref)
            != (accepted.scope_ref, accepted.application_ref, accepted.environment,
                accepted.security_domain_ref)
            or accepted.security_domain_ref != binding.security_domain_ref
        ):
            raise invalid("Protected participant differs from its actual allocation.", status=409)
        plan = coordination._record(
            legacy.legacy_scope_ref, "plan", legacy.plan_ref, OnboardingPlan)
        source = getattr(plan.subject, "approved_source_binding", None)
        if source is not None:
            digest = content_digest(source)
        elif plan.subject.kind == "effective-binding-snapshot":
            snapshot = coordination._record(
                legacy.legacy_scope_ref, "snapshot", plan.subject.snapshot_ref,
                EffectiveBindingSnapshot)
            digest = content_digest({
                "source_revision": snapshot.source_revision, "sdk_release_ref": snapshot.sdk_release_ref,
            })
        else:
            raise invalid("Protected effect has no supported original source subject.", status=409)
        if digest != value.legacy_source_digest:
            raise invalid("Protected participant original source changed.", status=409)
        coordination.repository.get_artifact(
            legacy.legacy_scope_ref, value.legacy_source_artifact)
        checks.extend(Check(record.scope_ref, record.kind, record.ref, record.revision)
                      for record in legacy.records)
    return tuple(checks)


class MaintenanceClassificationPort(Protocol):
    """Installed finite signer/read-back; no browser-owned authority fields."""

    def classify(self, binding, legacy, manifest) -> MaintenanceClassification: ...


class MaintenanceReviewService:
    """Distinct prephase authority; never exposes an acceptance read subject."""

    def __init__(self, coordination, *, owner_port: MaintenanceClassificationPort | None = None,
                 clock=None):
        self.coordination = coordination
        self.service = coordination.service
        self.repository = coordination.repository
        self.owner_port = owner_port
        self.clock = clock or coordination.clock

    def _now(self):
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise invalid("Maintenance classification requires a trusted aware clock.", status=503)
        return value.astimezone(UTC)

    def _fresh(self, proof):
        now = self._now()
        if (
            not fresh(proof.observed_at, proof.expires_at, now)
            or not proof.not_before <= now < proof.permission_expires_at
        ):
            raise invalid("Maintenance classification permission is expired or not current.",
                          "maintenance_classification_expired", 409)

    def _classify(self, binding, legacy, manifest):
        method = None if self.owner_port is None else getattr(self.owner_port, "classify", None)
        if not callable(method):
            raise invalid("An independent maintenance classification owner is required.",
                          "maintenance_classification_unavailable", 503)
        try:
            value = method(binding, legacy, manifest)
            if isinstance(value, MaintenanceClassification):
                value = value.model_dump(mode="json", warnings=False)
            return MaintenanceClassification.model_validate(value)
        except Exception:
            raise invalid("Current independent maintenance classification is unavailable.",
                          "maintenance_classification_unavailable", 503) from None

    @staticmethod
    def _bound_manifest(binding, legacy, manifest):
        if (
            manifest.infrastructure_binding.security_domain_ref != binding.security_domain_ref
            or manifest.infrastructure_binding.shared_resource_ref != legacy.legacy_target_identity
            or manifest.legacy_snapshot_digest != legacy.digest
            or manifest.expected_source_digest is None
        ):
            raise invalid("Maintenance manifest differs from exact legacy/shared ownership.",
                          "maintenance_classification_mismatch", 409)

    def _bound_proof(self, binding, legacy, manifest, proof, *, require_fresh=True):
        self._bound_manifest(binding, legacy, manifest)
        if (
            proof.scope_ref != binding.scope_ref
            or proof.legacy_snapshot_digest != legacy.digest
            or proof.infrastructure_binding != manifest.infrastructure_binding
            or proof.manifest_digest != content_digest(manifest)
            or proof.before_configuration_digest != manifest.before_configuration_digest
            or proof.expected_configuration_digest != manifest.expected_configuration_digest
            or proof.expected_source_digest != manifest.expected_source_digest
            or proof.invariant_digest != manifest.invariant_digest
            or not all((
                proof.inventory_complete, proof.classification_verified,
                proof.old_dispatch_excluded, proof.participating_writers_excluded,
                proof.legacy_records_preserved, proof.financial_obligations_preserved,
                proof.owner_authority_current,
            ))
        ):
            raise invalid("Maintenance classification lacks exact finite owner approval.",
                          "maintenance_classification_mismatch", 409)
        if require_fresh:
            self._fresh(proof)

    def create(self, binding, principal, key, envelope):
        self.coordination._scope(binding, principal, action=AUTHORIZE_ACTION)
        if AUTHORIZE_ACTION not in principal.actions:
            raise invalid("Maintenance classification requires the finite owner action.", status=403)
        self.service._create(envelope)
        prior, _, _ = self.service._existing(binding.scope_ref, ACTION, principal, key, envelope)
        if prior:
            review = self.service.replay_result(prior, MaintenanceReview)
            principal.require("onboarding:read", review.legacy.legacy_scope_ref)
            for value in review.owner_evidence.protected_participants:
                principal.require("onboarding:read", value.legacy.legacy_scope_ref)
            return review
        payload = envelope.payload
        principal.require("onboarding:read", payload.legacy_scope_ref or binding.scope_ref)
        legacy = self.coordination._legacy(
            binding, payload.legacy_operation_ref, payload.legacy_effect_ref,
            payload.legacy_target_identity, legacy_scope_ref=payload.legacy_scope_ref)
        manifest = payload.manifest
        self._bound_manifest(binding, legacy, manifest)
        proof = self._classify(binding, legacy, manifest)
        self._bound_proof(binding, legacy, manifest, proof)
        for value in proof.protected_participants:
            principal.require("onboarding:read", value.legacy.legacy_scope_ref)
        protected_checks = protected_preservation_checks(
            self.coordination, binding, proof.protected_participants)
        self.repository.get_artifact(legacy.legacy_scope_ref, proof.legacy_source_artifact)
        self.repository.get_artifact(binding.scope_ref, manifest.manifest_artifact)
        self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact)
        self.service.assert_read_set(binding, proof.read_set)
        values = dict(
            **header(new_ref(MAINTENANCE_REVIEW_KIND), binding.scope_ref, actor(principal), now=self._now()),
            legacy=legacy, manifest=manifest, owner_evidence=proof,
            infrastructure_fence=self.coordination._infrastructure_fence(proof),
        )
        provisional = MaintenanceReview(**values, review_digest="sha256:" + "0" * 64)
        review = MaintenanceReview(**values, review_digest=content_digest(provisional.content()))
        checks = self.coordination._preservation_checks(binding, review)
        infrastructure = self.coordination._infrastructure_check(review)
        self._fresh(proof)
        # The normal idempotency command consumes the final transaction slot.
        actions = exact_atomic_actions(
            (*checks, *protected_checks, infrastructure, Write(
                binding.scope_ref, MAINTENANCE_REVIEW_KIND, review.ref, review)), maximum=99)
        return self.service._commit(
            binding.scope_ref, ACTION, principal, key, envelope,
            actions,
            MAINTENANCE_REVIEW_KIND, review,
        )

    def _review(self, binding, ref):
        self.coordination._scope(binding)
        review = self.coordination._record(
            binding.scope_ref, MAINTENANCE_REVIEW_KIND, ref, MaintenanceReview)
        return self._checked_review(binding, ref, review)

    def _checked_review(self, binding, ref, review):
        if (
            review.scope_ref != binding.scope_ref or review.ref != ref
            or review.phase != "shared-maintenance-only"
            or review.review_digest != content_digest(review.content())
        ):
            raise invalid("Maintenance review differs from its immutable phase/scope/content.", status=409)
        # Historical classification remains an immutable preservation subject.
        # Acquisition checks freshness; release requires separate current owner
        # permission and read-back, never an extension of this expired review.
        self._bound_proof(
            binding, review.legacy, review.manifest, review.owner_evidence, require_fresh=False)
        self.coordination._preservation_checks(binding, review)
        protected_preservation_checks(
            self.coordination, binding, review.owner_evidence.protected_participants)
        self.repository.get_artifact(
            review.legacy.legacy_scope_ref, review.owner_evidence.legacy_source_artifact)
        return review

    def get(self, binding, principal, ref):
        self.coordination._scope(binding, principal)
        # Read only the permitted new-scope sidecar before authorizing the exact
        # old scope. Use that same immutable snapshot for validation, rather than
        # reloading a possibly changed legacy selector between grant and I/O.
        review = self.coordination._record(
            binding.scope_ref, MAINTENANCE_REVIEW_KIND, ref, MaintenanceReview)
        principal.require("onboarding:read", review.legacy.legacy_scope_ref)
        for value in review.owner_evidence.protected_participants:
            principal.require("onboarding:read", value.legacy.legacy_scope_ref)
        return self._checked_review(binding, ref, review)
