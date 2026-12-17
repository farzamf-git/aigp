"""Additive, owner-approved coordination; never a release of historical uncertainty."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Protocol

from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationAuthorization,
    CoordinationAuthorizationStatus,
    CoordinationBinding,
    CoordinationCurrentState,
    CoordinationDispatchReceipt,
    CoordinationOwnerEvidence,
    CoordinationOwnerGrant,
    CoordinationRecordFence,
    CoordinationReview,
    LegacyCoordinationSnapshot,
    fresh,
)
from aigp_console_api.onboarding.native_budget_transition import NativeBudgetCounterBaseline
from aigp_console_api.onboarding.service import actor, header, invalid, new_ref
from aigp_console_api.onboarding_contracts import (
    EffectiveBindingSnapshot,
    EffectRecord,
    EnvironmentBinding,
    ExecutionGrantRef,
    ExternalOperationRecord,
    OnboardingApproval,
    OnboardingJob,
    OnboardingOperation,
    OnboardingPlan,
    PlanStatus,
    ReadSetSubject,
    TargetFence,
    VerificationRecord,
    changed,
    content_digest,
)
from aigp_console_api.onboarding_repository import Check, Write

TARGET_SCOPE = "onboarding-target-coordination"
AUTHORIZE_ACTION = "onboarding:fence:authorize"
REVIEW_KIND = "coordination-review"
AUTHORIZATION_KIND = "coordination-authorization"
STATUS_KIND = "coordination-status"
SUBJECT_KIND = "coordination-review"
DISPATCH_KIND = "coordination-dispatch"


def target_fence_ref(identity: str) -> str:
    """Same target-key algorithm as the historical executor."""
    return "target-fence:" + hashlib.sha256(identity.encode()).hexdigest()


def authorization_ref(binding, plan) -> str:
    return "coordination-authorization:" + content_digest(
        (binding.scope_ref, plan.ref, plan.plan_digest)
    ).removeprefix("sha256:")


def authorization_status_ref(ref: str) -> str:
    return "coordination-status:" + hashlib.sha256(ref.encode()).hexdigest()


def dispatch_receipt_ref(operation_ref, effect_ref):
    return "coordination-dispatch:" + content_digest(
        (operation_ref, effect_ref)
    ).removeprefix("sha256:")


class CoordinationOwnerPort(Protocol):
    """Installed owner implementation; its proofs cannot be submitted through HTTP."""

    def review(self, binding, legacy: LegacyCoordinationSnapshot,
               requested: CoordinationBinding) -> CoordinationOwnerEvidence: ...
    def authorize(self, binding, review: CoordinationReview, plan: OnboardingPlan,
                  effect, principal) -> CoordinationOwnerGrant: ...
    def current(self, binding, review: CoordinationReview,
                authorization: CoordinationAuthorization,
                plan: OnboardingPlan) -> CoordinationCurrentState: ...


class CoordinationService:
    """Commands and immutable owner preconditions for one explicit fresh plan."""

    def __init__(self, onboarding_service, *, owner_port: CoordinationOwnerPort | None = None,
                 clock=None):
        self.service = onboarding_service
        self.repository = onboarding_service.repository
        self.owner_port = owner_port
        self.clock = clock or (lambda: datetime.now(UTC))

    def _now(self):
        now = self.clock()
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise invalid("A trusted aware coordination clock is required.", status=503)
        return now.astimezone(UTC)

    def _scope(self, binding, principal=None, *, action=None):
        if principal is not None:
            principal.require(action or "onboarding:read", binding.scope_ref)
            if binding.security_domain_ref != principal.identity.security_domain_id:
                raise invalid("Coordination security domain is not permitted.", "action_denied", 403)
            if (principal.identity.expires_at is not None
                    and principal.identity.expires_at <= self._now()):
                raise invalid("Current coordination identity expired.", "action_denied", 403)
        current = self.repository.get(binding.scope_ref, "binding", binding.ref, EnvironmentBinding)
        if current != binding or binding.security_domain_ref is None:
            raise invalid("Current application environment binding is required.",
                          "coordination_scope_changed", 409)

    def _owner(self, name, model, *args):
        method = None if self.owner_port is None else getattr(self.owner_port, name, None)
        if not callable(method):
            raise invalid("A trusted coordination owner port is required.",
                          "coordination_owner_unavailable", 503)
        try:
            value = method(*args)
            # Revalidate even an existing model: model_copy/construct in an
            # owner implementation must not bypass closed fields or StrictBool.
            if isinstance(value, model):
                value = value.model_dump(mode="json")
            return model.model_validate(value)
        except Exception:
            raise invalid("Current coordination owner evidence is unavailable.",
                          "coordination_owner_unavailable", 503) from None

    def _record(self, scope, kind, ref, model):
        record = self.repository.get(scope, kind, ref, model)
        if record is None:
            raise invalid("Required scoped coordination subject is unavailable.",
                          "coordination_subject_unavailable", 409)
        if record.scope_ref != scope or record.ref != ref:
            raise invalid("Scoped coordination subject metadata differs from its exact key.", status=409)
        return record

    def _acceptance_scope(self, binding, requested):
        if (
            requested.domain != "application-acceptance"
            or (requested.security_domain_ref, requested.application_ref,
                requested.environment, requested.scope_ref)
            != (binding.security_domain_ref, binding.application_ref,
                binding.environment, binding.scope_ref)
        ):
            raise invalid("Acceptance coordination differs from this exact binding.",
                          "coordination_scope_mismatch", 409)

    def _legacy(self, binding, operation_ref, effect_ref, identity, *, legacy_scope_ref=None):
        scope = legacy_scope_ref or binding.scope_ref
        operation = self._record(scope, "operation", operation_ref, OnboardingOperation)
        effect = self._record(scope, "effect", effect_ref, EffectRecord)
        plan = self._record(scope, "plan", operation.plan_ref, OnboardingPlan)
        legacy_binding = binding
        if scope != binding.scope_ref:
            subjects = tuple(value for value in plan.read_set
                             if value.subject_kind == "environment-binding")
            if len(subjects) != 1:
                raise invalid("Legacy cross-scope plan requires its exact environment binding.",
                              "coordination_legacy_conflict", 409)
            legacy_binding = self._record(scope, "binding", subjects[0].subject_ref,
                                          EnvironmentBinding)
            if legacy_binding.security_domain_ref != binding.security_domain_ref:
                raise invalid("Legacy scope belongs to another security domain.",
                              "coordination_scope_mismatch", 409)
            # Preserve the current binding as a new review precondition, without
            # requiring expired historical source/binding authority to be current.
            # The old plan bytes/digest stay immutable and are never reapproved.
        status = self._record(scope, "plan-status", "plan-status:" + plan.ref, PlanStatus)
        grant = self._record(scope, "grant", operation.execution_grant_ref, ExecutionGrantRef)
        job = self._record(scope, "job", operation.job_ref, OnboardingJob)
        fence = self._record(TARGET_SCOPE, "target", target_fence_ref(identity), TargetFence)
        planned = next((item for item in plan.effects if item.effect_id == effect.effect_id), None)
        now = self._now()
        fields = (
            "effect_id", "owner", "adapter_ref", "adapter_version", "action",
            "target_binding_ref", "dependency_ids", "precondition", "desired_postcondition_digest",
        )
        if (
            plan.scope_ref != scope or plan.plan_digest != content_digest(plan.content())
            or operation.plan_digest != plan.plan_digest
            or status.plan_ref != plan.ref or status.plan_digest != plan.plan_digest
            or status.operation_ref != operation.ref or status.state != "applying"
            or job.operation_ref != operation.ref
            or effect.operation_ref != operation.ref or effect.ref not in operation.effect_refs
            or effect.ref != "effect:" + operation.ref + ":" + effect.effect_id
            or planned is None
            or any(getattr(effect, field) != getattr(planned, field) for field in fields)
            or effect.target_epoch != planned.precondition.target_epoch + 1
            or operation.state not in {"running", "waiting_provider", "reconciliation_required"}
            or effect.state not in {"dispatching", "waiting_provider", "uncertain", "applied"}
            or effect.dispatch_at is None or effect.dispatch_at > now
            or grant.grant_ref != grant.ref
            or grant.approved_plan_ref != plan.ref or grant.approved_plan_digest != plan.plan_digest
            or grant.actor_ref != operation.requested_by_ref or effect.ref not in grant.allowed_effect_refs
            or grant.revocation_status == "current" and now < grant.expires_at
            or fence.operation_ref != operation.ref or fence.effect_ref != effect.ref
            or fence.target_binding_ref != effect.target_binding_ref
            or not fence.unresolved or fence.epoch != effect.target_epoch
        ):
            raise invalid("Legacy uncertainty lacks its exact preserved ownership and dispatch fences.",
                          "coordination_legacy_conflict", 409)
        self.repository.get_artifact(scope, planned.payload.input_artifact)
        records = [
            ("binding", legacy_binding), ("operation", operation), ("effect", effect),
            ("plan", plan), ("plan-status", status), ("grant", grant), ("job", job),
            ("target", fence),
        ]
        if plan.subject.kind == "effective-binding-snapshot":
            snapshot = self._record(
                scope, "snapshot", plan.subject.snapshot_ref, EffectiveBindingSnapshot)
            if (
                snapshot.scope_ref != scope
                or snapshot.snapshot_digest != plan.subject.snapshot_digest
            ):
                raise invalid("Legacy source snapshot differs from its immutable plan subject.",
                              "coordination_legacy_conflict", 409)
            self.repository.get_artifact(scope, snapshot.canonical_artifact)
            records.append(("snapshot", snapshot))
        if status.approval_ref is not None:
            approval = self._record(scope, "approval", status.approval_ref, OnboardingApproval)
            if (approval.plan_ref, approval.plan_digest, approval.decision) != (
                plan.ref, plan.plan_digest, "approve",
            ):
                raise invalid("Legacy plan approval differs from its immutable intent.", status=409)
            records.append(("approval", approval))
        if effect.provider_operation_ref is not None:
            external = self._record(scope, "external", effect.provider_operation_ref,
                                    ExternalOperationRecord)
            if external.effect_ref != effect.ref or external.terminal_outcome is not None:
                raise invalid("Legacy external operation requires owner resolution.", status=409)
            records.append(("external", external))
        return LegacyCoordinationSnapshot(
            legacy_scope_ref=scope, operation_ref=operation.ref, effect_ref=effect.ref, plan_ref=plan.ref,
            plan_digest=plan.plan_digest, command_digest=operation.command_digest,
            legacy_target_identity=identity, legacy_fence_ref=fence.ref, legacy_epoch=fence.epoch,
            effect_owner=effect.owner, effect_action=effect.action, effect_kind=planned.payload.kind,
            effect_purpose=plan.purpose, adapter_ref=effect.adapter_ref,
            adapter_version=effect.adapter_version, payload_artifact=planned.payload.input_artifact,
            desired_postcondition_digest=effect.desired_postcondition_digest,
            records=tuple(CoordinationRecordFence(
                scope_ref=value.scope_ref, kind=kind, ref=value.ref, revision=value.revision,
                digest=content_digest(value),
            ) for kind, value in records),
        )

    def _owner_evidence(self, binding, legacy, requested):
        proof = self._owner("review", CoordinationOwnerEvidence, binding, legacy, requested)
        self._acceptance_scope(binding, proof.acceptance_binding)
        if (
            proof.scope_ref != binding.scope_ref or proof.legacy_snapshot_digest != legacy.digest
            or proof.acceptance_binding != requested
            or proof.infrastructure_binding.shared_resource_ref != legacy.legacy_target_identity
            or proof.infrastructure_binding.security_domain_ref != binding.security_domain_ref
            or not all((
                proof.classification_verified, proof.old_dispatch_excluded,
                proof.participating_writers_excluded, proof.legacy_records_preserved,
                proof.financial_obligations_preserved,
            ))
            or not fresh(proof.observed_at, proof.expires_at, self._now())
        ):
            raise invalid("Owner proof does not authorize this exact preserved partition.",
                          "coordination_owner_ineligible", 409)
        self.repository.get_artifact(binding.scope_ref, proof.evidence_artifact)
        self.service.assert_read_set(binding, proof.read_set)
        return proof

    def _infrastructure_fence(self, evidence):
        ref = target_fence_ref(evidence.infrastructure_binding.identity)
        fence = self.repository.get(TARGET_SCOPE, "target", ref, TargetFence)
        if fence is None:
            return None
        if fence.scope_ref != TARGET_SCOPE or fence.ref != ref:
            raise invalid("Shared infrastructure fence metadata differs from its canonical key.", status=409)
        if fence.unresolved or fence.operation_ref is not None or fence.effect_ref is not None:
            raise invalid("Shared infrastructure maintenance is not independently complete.",
                          "coordination_maintenance_conflict", 409)
        return CoordinationRecordFence(
            scope_ref=TARGET_SCOPE, kind="target", ref=ref,
            revision=fence.revision, digest=content_digest(fence),
        )

    def _infrastructure_check(self, review):
        # This check must accompany the acceptance claim; an owner read alone
        # cannot prevent a simultaneous infrastructure lease claim.
        current = self._infrastructure_fence(review.owner_evidence)
        if current != review.infrastructure_fence:
            raise invalid("Shared infrastructure coordination changed; prepare a new review.",
                          "coordination_maintenance_conflict", 409)
        return Check(
            TARGET_SCOPE, "target",
            target_fence_ref(review.owner_evidence.infrastructure_binding.identity),
            None if current is None else current.revision,
        )

    def create_review(self, binding, principal, key, envelope):
        self._scope(binding, principal, action="onboarding:plan")
        self.service._create(envelope)
        old, _, _ = self.service._existing(
            binding.scope_ref, "onboarding:coordination:review", principal, key, envelope)
        if old:
            return self.service.replay_result(old, CoordinationReview)
        payload = envelope.payload
        self._acceptance_scope(binding, payload.acceptance_binding)
        principal.require("onboarding:read", payload.legacy_scope_ref or binding.scope_ref)
        legacy = self._legacy(binding, payload.legacy_operation_ref, payload.legacy_effect_ref,
                              payload.legacy_target_identity, legacy_scope_ref=payload.legacy_scope_ref)
        proof = self._owner_evidence(binding, legacy, payload.acceptance_binding)
        values = dict(**header(new_ref("coordination-review"), binding.scope_ref, actor(principal)),
                      legacy=legacy, owner_evidence=proof,
                      infrastructure_fence=self._infrastructure_fence(proof))
        provisional = CoordinationReview(**values, review_digest="sha256:" + "0" * 64)
        review = CoordinationReview(**values, review_digest=content_digest(provisional.content()))
        checks = self._preservation_checks(binding, review)
        infrastructure_check = self._infrastructure_check(review)
        if not fresh(proof.observed_at, proof.expires_at, self._now()):
            raise invalid("Owner evidence expired during preservation checks.", status=409)
        return self.service._commit(
            binding.scope_ref, "onboarding:coordination:review", principal, key, envelope,
            (*checks, infrastructure_check,
             Write(binding.scope_ref, REVIEW_KIND, review.ref, review)), REVIEW_KIND, review,
        )

    def get_review(self, binding, principal, ref):
        self._scope(binding, principal)
        review = self._review(binding, ref)
        principal.require("onboarding:read", review.legacy.legacy_scope_ref)
        return review

    def _review(self, binding, ref):
        review = self._record(binding.scope_ref, REVIEW_KIND, ref, CoordinationReview)
        if review.review_digest != content_digest(review.content()):
            raise invalid("Coordination review content changed.", status=409)
        self._acceptance_scope(binding, review.owner_evidence.acceptance_binding)
        return review

    def _preservation_checks(self, binding, review):
        legacy = self._legacy(binding, review.legacy.operation_ref, review.legacy.effect_ref,
                              review.legacy.legacy_target_identity,
                              legacy_scope_ref=review.legacy.legacy_scope_ref)
        if legacy != review.legacy:
            raise invalid("Legacy records changed; a new owner review is required.",
                          "coordination_legacy_conflict", 409)
        checks = tuple(Check(value.scope_ref, value.kind, value.ref, value.revision)
                       for value in legacy.records)
        if legacy.legacy_scope_ref != binding.scope_ref:
            checks += (Check(binding.scope_ref, "binding", binding.ref, binding.revision),)
        return checks

    def read_subject(self, binding, review_ref):
        self._scope(binding)
        review = self._review(binding, review_ref)
        if not fresh(review.owner_evidence.observed_at, review.owner_evidence.expires_at,
                     self._now()):
            raise invalid("Coordination review owner evidence is stale.", status=409)
        return ReadSetSubject(
            subject_ref=review.ref, subject_kind=SUBJECT_KIND, logical_revision=review.revision,
            digest=review.review_digest, observed_at=review.owner_evidence.observed_at,
            expires_at=review.owner_evidence.expires_at,
            invalidation_rule_ref="rule:exact-owner-coordination-review",
        )

    def resolve_read_subject(self, binding, subject):
        if subject.subject_kind != SUBJECT_KIND:
            raise invalid("Coordination resolver does not own this read-set kind.", status=409)
        review = self._review(binding, subject.subject_ref)
        # Do not call service.assert_read_set here: that would recurse through this resolver.
        self._preservation_checks(binding, review)
        current = self.read_subject(binding, review.ref)
        return SimpleNamespace(revision=current.logical_revision, digest=current.digest,
                               provider_version=None)

    def _plan_review(self, binding, plan):
        subjects = tuple(item for item in plan.read_set if item.subject_kind == SUBJECT_KIND)
        if len(subjects) != 1:
            raise invalid("Fresh acceptance requires exactly one immutable coordination review.", status=409)
        review = self._review(binding, subjects[0].subject_ref)
        expected = self.read_subject(binding, review.ref)
        if subjects[0] != expected:
            raise invalid("Fresh plan does not bind the exact current review.", status=409)
        self._preservation_checks(binding, review)
        self._infrastructure_check(review)
        return review

    def _fresh_plan(self, binding, plan, *, persisted=True):
        self._scope(binding)
        if (
            plan.scope_ref != binding.scope_ref or plan.purpose != "activation"
            or plan.allow_removals or plan.allow_replacements
            or plan.plan_digest != content_digest(plan.content())
            or plan.expires_at <= self._now()
            or len(plan.effects) != 1
        ):
            raise invalid("A bounded single-effect fresh acceptance plan is required.", status=409)
        if persisted and self._record(binding.scope_ref, "plan", plan.ref, OnboardingPlan) != plan:
            raise invalid("Current fresh plan differs from its immutable content.", status=409)
        review = self._plan_review(binding, plan)
        if plan.ref == review.legacy.plan_ref:
            raise invalid("A legacy plan cannot become a fresh acceptance plan.", status=409)
        self.service.assert_read_set(binding, review.owner_evidence.read_set)
        self.repository.get_artifact(binding.scope_ref, plan.effects[0].payload.input_artifact)
        return review

    def check_plan(self, binding, plan, planned_effect, *, require_authorization=True):
        """Root wires this into plan validation; preparing a plan needs only its review."""
        review = self._fresh_plan(binding, plan, persisted=require_authorization)
        if planned_effect != plan.effects[0]:
            raise invalid("Coordination cannot authorize another effect in this plan.", status=409)
        registration = self.service.adapters.get(planned_effect.payload.kind)
        expected = target_fence_ref(review.owner_evidence.acceptance_binding.identity)
        if (
            registration is None or registration.owner != planned_effect.owner
            or registration.adapter_ref != planned_effect.adapter_ref
            or registration.adapter_version != planned_effect.adapter_version
            or planned_effect.action not in registration.actions
            or "activation" not in registration.purposes
            or registration.destructive or registration.replacement
        ):
            raise invalid("Effect is not its approved non-destructive acceptance registration.", status=409)
        if registration.target_identity(planned_effect, binding) != expected:
            raise invalid("Registered effect does not resolve the exact canonical acceptance identity.",
                          "coordination_identity_mismatch", 409)
        if require_authorization:
            self.check_authorization(binding, plan)
        return review.owner_evidence.acceptance_binding

    def authorize_acceptance(self, binding, principal, key, envelope):
        self._scope(binding, principal, action=AUTHORIZE_ACTION)
        # Wildcard development grants are not an owner-issued finite partition capability.
        if AUTHORIZE_ACTION not in principal.actions:
            raise invalid("A finite scoped owner authorization is required.", "action_denied", 403)
        old, _, _ = self.service._existing(binding.scope_ref, AUTHORIZE_ACTION, principal, key, envelope)
        if old:
            return self.service.replay_result(old, CoordinationAuthorization)
        payload = envelope.payload
        plan = self._record(binding.scope_ref, "plan", payload.plan_ref, OnboardingPlan)
        subjects = tuple(value for value in plan.read_set if value.subject_kind == SUBJECT_KIND)
        if len(subjects) != 1:
            raise invalid("Fresh acceptance requires exactly one coordination review.", status=409)
        scoped_review = self._review(binding, subjects[0].subject_ref)
        principal.require("onboarding:read", scoped_review.legacy.legacy_scope_ref)
        review = self._fresh_plan(binding, plan)
        self.check_plan(binding, plan, plan.effects[0], require_authorization=False)
        self.service._expected(envelope, review)
        if payload.plan_digest != plan.plan_digest:
            raise invalid("Authorization must name the exact fresh plan digest.", status=409)
        effect = plan.effects[0]
        if payload.effect_id != effect.effect_id:
            raise invalid("Authorization must name the exact fresh acceptance effect.", status=409)
        status = self._record(binding.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
        if (status.plan_ref, status.plan_digest, status.state) != (plan.ref, plan.plan_digest, "ready"):
            raise invalid("Only a freshly prepared plan is eligible for partition authorization.", status=409)
        grant = self._owner("authorize", CoordinationOwnerGrant, binding, review, plan, effect, principal)
        now = self._now()
        if (
            grant.scope_ref != binding.scope_ref or grant.review_digest != review.review_digest
            or (grant.plan_ref, grant.plan_digest, grant.effect_id)
            != (plan.ref, plan.plan_digest, effect.effect_id)
            or grant.owner_ref != review.owner_evidence.owner_ref
            or grant.source_digest != review.owner_evidence.source_digest
            or grant.current_configuration_digest != review.owner_evidence.current_configuration_digest
            or not grant.not_before <= now < grant.expires_at
            or grant.expires_at > min(plan.expires_at, review.owner_evidence.expires_at)
        ):
            raise invalid("Current owner grant differs from this exact fresh plan.", status=409)
        self.repository.get_artifact(binding.scope_ref, grant.evidence_artifact)
        ref = authorization_ref(binding, plan)
        values = dict(
            **header(ref, binding.scope_ref, actor(principal)), review_ref=review.ref,
            review_digest=review.review_digest, acceptance_binding=review.owner_evidence.acceptance_binding,
            plan_ref=plan.ref, plan_digest=plan.plan_digest, effect_id=effect.effect_id,
            owner=effect.owner, action=effect.action, adapter_ref=effect.adapter_ref,
            adapter_version=effect.adapter_version,
            desired_postcondition_digest=effect.desired_postcondition_digest,
            payload_digest=effect.payload.input_artifact.digest, owner_grant=grant,
            authorization_evidence_ref=principal.require(AUTHORIZE_ACTION, binding.scope_ref),
        )
        provisional = CoordinationAuthorization(**values, authorization_digest="sha256:" + "0" * 64)
        authorization = CoordinationAuthorization(
            **values, authorization_digest=content_digest(provisional.content()))
        current = CoordinationAuthorizationStatus(
            **header(authorization_status_ref(ref), binding.scope_ref, actor(principal)),
            authorization_ref=ref, authorization_digest=authorization.authorization_digest,
        )
        preservation_checks = self._preservation_checks(binding, review)
        infrastructure_check = self._infrastructure_check(review)
        self._check_times(review, authorization, plan)
        return self.service._commit(
            binding.scope_ref, AUTHORIZE_ACTION, principal, key, envelope,
            (*preservation_checks, infrastructure_check,
             Check(binding.scope_ref, REVIEW_KIND, review.ref, review.revision),
             Check(binding.scope_ref, "plan", plan.ref, plan.revision),
             Check(binding.scope_ref, "plan-status", status.ref, status.revision),
             Write(binding.scope_ref, AUTHORIZATION_KIND, ref, authorization),
             Write(binding.scope_ref, STATUS_KIND, current.ref, current)),
            AUTHORIZATION_KIND, authorization,
        )

    def authorization_for_plan(self, binding, plan):
        self._scope(binding)
        authorization = self._record(binding.scope_ref, AUTHORIZATION_KIND,
                                     authorization_ref(binding, plan), CoordinationAuthorization)
        status = self._record(binding.scope_ref, STATUS_KIND,
                              authorization_status_ref(authorization.ref),
                              CoordinationAuthorizationStatus)
        if (
            authorization.authorization_digest != content_digest(authorization.content())
            or authorization.plan_ref != plan.ref or authorization.plan_digest != plan.plan_digest
            or status.authorization_ref != authorization.ref
            or status.authorization_digest != authorization.authorization_digest
        ):
            raise invalid("Authorization differs from its immutable plan binding.", status=409)
        return authorization, status

    def revoke_authorization(self, binding, principal, authorization_ref, key, envelope):
        self._scope(binding, principal, action=AUTHORIZE_ACTION)
        if AUTHORIZE_ACTION not in principal.actions:
            raise invalid("A finite scoped owner authorization is required.", "action_denied", 403)
        old, _, _ = self.service._existing(
            binding.scope_ref, "onboarding:coordination:revoke", principal, key, envelope)
        if old:
            return self.service.replay_result(old, CoordinationAuthorizationStatus)
        authorization = self._record(binding.scope_ref, AUTHORIZATION_KIND, authorization_ref,
                                     CoordinationAuthorization)
        status = self._record(binding.scope_ref, STATUS_KIND,
                              authorization_status_ref(authorization.ref),
                              CoordinationAuthorizationStatus)
        self.service._expected(envelope, status)
        if status.state != "current":
            raise invalid("Authorization is already revoked.", status=409)
        revoked = changed(status, actor(principal), state="revoked",
                          reason_code=envelope.payload.reason_code)
        return self.service._commit(
            binding.scope_ref, "onboarding:coordination:revoke", principal, key, envelope,
            (Check(binding.scope_ref, AUTHORIZATION_KIND, authorization.ref, authorization.revision),
             Write(binding.scope_ref, STATUS_KIND, revoked.ref, revoked, status.revision)),
            STATUS_KIND, revoked,
        )

    def _checked_authorization(self, binding, plan, *, owner_current=True):
        review = self._fresh_plan(binding, plan)
        authorization, status = self.authorization_for_plan(binding, plan)
        effect = plan.effects[0]
        fields = ("effect_id", "owner", "action", "adapter_ref", "adapter_version",
                  "desired_postcondition_digest")
        grant = authorization.owner_grant
        if (
            authorization.review_ref != review.ref or authorization.review_digest != review.review_digest
            or authorization.acceptance_binding != review.owner_evidence.acceptance_binding
            or any(getattr(authorization, name) != getattr(effect, name) for name in fields)
            or authorization.payload_digest != effect.payload.input_artifact.digest
            or status.state != "current" or not grant.not_before <= self._now() < grant.expires_at
        ):
            raise invalid("Current partition authorization is ineligible.", "coordination_ineligible", 409)
        if owner_current:
            state = self._owner("current", CoordinationCurrentState, binding, review, authorization, plan)
            self._check_current_state(binding, plan, review, authorization, state)
        if self._record(binding.scope_ref, STATUS_KIND, status.ref,
                        CoordinationAuthorizationStatus) != status:
            raise invalid("Partition authorization changed during owner verification.", status=409)
        self._check_times(review, authorization, plan)
        return authorization, status, review

    def _check_current_state(self, binding, plan, review, authorization, state):
        grant = authorization.owner_grant
        if (
            state.scope_ref != binding.scope_ref or state.review_digest != review.review_digest
            or state.plan_digest != plan.plan_digest or state.owner_grant_ref != grant.owner_grant_ref
            or state.source_digest != grant.source_digest
            or state.current_configuration_digest != grant.current_configuration_digest
            or not all((state.owner_authority_current, state.old_dispatch_excluded,
                        state.participating_writers_excluded, state.financial_obligations_preserved))
            or not fresh(state.observed_at, state.expires_at, self._now())
        ):
            raise invalid("Current owner read-back denies fresh acceptance.", status=409)

    def _publication_checks(self, binding, review, authorization):
        method = getattr(self.owner_port, "publication_checks", None)
        if method is None:
            return ()
        checks = method(binding, review, authorization)
        if (not isinstance(checks, tuple) or len(checks) > 8
                or any(not isinstance(value, Check) for value in checks)):
            raise invalid("Owner publication returned invalid atomic checks.", status=503)
        return checks

    def nonacceptance_checks(self, binding, plan, operation, effect, execution_grant, proof):
        """Current independent resolution permission, never expired acceptance authority."""
        self._scope(binding)
        method = getattr(self.owner_port, "nonacceptance_checks", None)
        if not callable(method):
            raise invalid("An independent current nonacceptance owner port is required.", status=503)
        checks = method(binding, plan, operation, effect, execution_grant, proof)
        if (not isinstance(checks, tuple) or not checks
                or any(not isinstance(value, Check) for value in checks)):
            raise invalid("Nonacceptance preservation is strictly Check-only.", status=503)
        return self._unique_checks(checks)

    @staticmethod
    def _unique_checks(checks):
        unique = {}
        for check in checks:
            key = (check.scope_ref, check.kind, check.ref)
            if key in unique and unique[key].expected_revision != check.expected_revision:
                raise invalid("Atomic coordination checks changed their expected revision.", status=409)
            unique[key] = check
        if len(unique) > 95:
            raise invalid("Completion exceeds its atomic check bound.", status=409)
        return tuple(unique.values())

    def _check_times(self, review, authorization, plan):
        now = self._now()
        proof, owner_grant = review.owner_evidence, authorization.owner_grant
        if (
            plan.expires_at <= now or not fresh(proof.observed_at, proof.expires_at, now)
            or not owner_grant.not_before <= now < owner_grant.expires_at
            or owner_grant.expires_at > min(plan.expires_at, proof.expires_at)
        ):
            raise invalid("Coordination permission expired during owner verification.",
                          "coordination_ineligible", 409)

    def check_authorization(self, binding, plan):
        """Required at approve/apply and immediately before a provider send."""
        return self._checked_authorization(binding, plan)[0]

    def dispatch_checks(self, binding, plan, operation, effect, execution_grant):
        """Append these checks to the SAME transaction that claims new intent."""
        # Keep the status revision read BEFORE the owner callback. A concurrent
        # revoke during that read-back must lose the later intent CAS.
        authorization, status, review = self._checked_authorization(binding, plan)
        self.check_plan(binding, plan, plan.effects[0], require_authorization=False)
        planned = plan.effects[0]
        now = self._now()
        immutable_fields = (
            "effect_id", "owner", "adapter_ref", "adapter_version", "action",
            "target_binding_ref", "dependency_ids", "precondition", "desired_postcondition_digest",
        )
        if (
            operation.scope_ref != binding.scope_ref or effect.scope_ref != binding.scope_ref
            or execution_grant.scope_ref != binding.scope_ref
            or (operation.plan_ref, operation.plan_digest) != (plan.ref, plan.plan_digest)
            or operation.ref == review.legacy.operation_ref
            or operation.execution_grant_ref != execution_grant.ref
            or operation.state != "running" or effect.state != "dispatching"
            or effect.dispatch_at is None or effect.dispatch_at > now
            or effect.operation_ref != operation.ref
            or effect.ref != "effect:" + operation.ref + ":" + planned.effect_id
            or operation.effect_refs != (effect.ref,)
            or any(getattr(effect, name) != getattr(planned, name) for name in immutable_fields)
            or effect.target_epoch != planned.precondition.target_epoch + 1
            or execution_grant.approved_plan_ref != plan.ref
            or execution_grant.grant_ref != execution_grant.ref
            or execution_grant.approved_plan_digest != plan.plan_digest
            or execution_grant.actor_ref != operation.requested_by_ref
            or execution_grant.allowed_effect_refs != operation.effect_refs
            or effect.ref not in execution_grant.allowed_effect_refs
            or execution_grant.revocation_status != "current"
            or not execution_grant.not_before <= now < execution_grant.expires_at <= plan.expires_at
        ):
            raise invalid("New intent differs from its exact execution grant.", status=409)
        current_operation = self._record(binding.scope_ref, "operation", operation.ref,
                                         OnboardingOperation)
        current_grant = self._record(binding.scope_ref, "grant", execution_grant.ref, ExecutionGrantRef)
        if current_operation != operation or current_grant != execution_grant:
            raise invalid("Current intent or execution authority changed.", status=409)
        checks = (
            *self._preservation_checks(binding, review),
            self._infrastructure_check(review),
            Check(binding.scope_ref, REVIEW_KIND, review.ref, review.revision),
            Check(binding.scope_ref, AUTHORIZATION_KIND, authorization.ref, authorization.revision),
            Check(binding.scope_ref, STATUS_KIND, status.ref, status.revision),
            Check(binding.scope_ref, "plan", plan.ref, plan.revision),
            Check(binding.scope_ref, "operation", operation.ref, operation.revision),
            Check(binding.scope_ref, "grant", execution_grant.ref, execution_grant.revision),
            *self._publication_checks(binding, review, authorization),
        )
        if len(checks) > 96:
            raise invalid("Coordination preconditions exceed the atomic intent bound.", status=409)
        # Owner/read-set/record lookups may take time. Their success cannot renew
        # the review, plan, owner permission or actual execution grant.
        self._check_times(review, authorization, plan)
        if not execution_grant.not_before <= self._now() < execution_grant.expires_at:
            raise invalid("Execution grant expired while checking intent.", status=409)
        return checks

    def _receipt(self, binding, plan, operation, effect, execution_grant, authorization):
        receipt = self._record(
            binding.scope_ref, DISPATCH_KIND, dispatch_receipt_ref(operation.ref, effect.ref),
            CoordinationDispatchReceipt,
        )
        if (
            receipt.revision != 1 or receipt.receipt_digest != content_digest(receipt.content())
            or receipt.operation_ref != operation.ref
            or (receipt.plan_ref, receipt.plan_digest) != (plan.ref, plan.plan_digest)
            or (receipt.effect_ref, receipt.effect_id, receipt.target_epoch)
            != (effect.ref, effect.effect_id, effect.target_epoch)
            or (receipt.authorization_ref, receipt.authorization_digest)
            != (authorization.ref, authorization.authorization_digest)
            or receipt.execution_grant_ref != execution_grant.ref
            or receipt.source_digest != authorization.owner_grant.source_digest
            or receipt.configuration_digest != authorization.owner_grant.current_configuration_digest
        ):
            raise invalid("Dispatch baseline does not own this exact approved effect.", status=409)
        return receipt

    def dispatch_actions(self, binding, plan, operation, effect, execution_grant, *, first_intent=False):
        """One exact create-only sidecar Write; all later send checks are read-only."""
        checks = self.dispatch_checks(binding, plan, operation, effect, execution_grant)
        authorization, status, review = self._checked_authorization(binding, plan, owner_current=False)
        ref = dispatch_receipt_ref(operation.ref, effect.ref)
        existing = self.repository.get(binding.scope_ref, DISPATCH_KIND, ref, CoordinationDispatchReceipt)
        if existing is not None:
            receipt = self._receipt(binding, plan, operation, effect, execution_grant, authorization)
            if first_intent:
                raise invalid("An existing dispatch receipt cannot create another effect intent.", status=409)
            return (*checks, Check(binding.scope_ref, DISPATCH_KIND, receipt.ref, receipt.revision))
        if not first_intent or self.repository.get(
            binding.scope_ref, "effect", effect.ref, EffectRecord,
        ) is not None:
            raise invalid("Current dispatch lacks its atomically captured baseline.", status=409)
        capture = getattr(self.owner_port, "capture_dispatch", None)
        if not callable(capture):
            raise invalid("A trusted dispatch baseline capture is required.", status=503)
        try:
            values = capture(binding, review, authorization, plan, operation, effect, execution_grant)
            if not isinstance(values, tuple) or len(values) > 24:
                raise ValueError("Owner returned an invalid finite counter inventory")
            baselines = tuple(NativeBudgetCounterBaseline.model_validate(
                value.model_dump(mode="json") if isinstance(value, NativeBudgetCounterBaseline) else value
            ) for value in values)
        except Exception:
            raise invalid("Exact signed native counter baseline is unavailable.", status=503) from None
        now = self._now()
        if any(not effect.dispatch_at <= value.observed_at <= now for value in baselines):
            raise invalid("Dispatch baseline was not captured for this new intent.", status=409)
        values = dict(
            **header(ref, binding.scope_ref, "service:aigp-onboarding-worker"),
            operation_ref=operation.ref, plan_ref=plan.ref, plan_digest=plan.plan_digest,
            effect_ref=effect.ref, effect_id=effect.effect_id, target_epoch=effect.target_epoch,
            authorization_ref=authorization.ref, authorization_digest=authorization.authorization_digest,
            execution_grant_ref=execution_grant.ref,
            source_digest=authorization.owner_grant.source_digest,
            configuration_digest=authorization.owner_grant.current_configuration_digest,
            counter_baselines=baselines,
        )
        provisional = CoordinationDispatchReceipt(**values, receipt_digest="sha256:" + "0" * 64)
        receipt = CoordinationDispatchReceipt(
            **values, receipt_digest=content_digest(provisional.content()),
        )
        if self._record(binding.scope_ref, STATUS_KIND, status.ref,
                        CoordinationAuthorizationStatus) != status:
            raise invalid("Partition authorization changed during baseline capture.", status=409)
        self._check_times(review, authorization, plan)
        if not execution_grant.not_before <= self._now() < execution_grant.expires_at:
            raise invalid("Execution grant expired during baseline capture.", status=409)
        return (*checks, *self._publication_checks(binding, review, authorization),
                Write(binding.scope_ref, DISPATCH_KIND, ref, receipt))

    def validate_dispatch_actions(self, actions, binding, plan, operation, effect, grant, *, first_intent):
        """The executor admits no trusted-provider Write beyond this closed receipt."""
        if not isinstance(actions, tuple) or not actions or len(actions) > 95:
            raise invalid("Coordination returned invalid atomic actions.", status=503)
        authorization, _ = self.authorization_for_plan(binding, plan)
        writes = tuple(value for value in actions if isinstance(value, Write))
        if any(not isinstance(value, (Write, Check)) for value in actions):
            raise invalid("Coordination may return only registered atomic actions.", status=503)
        if first_intent:
            if len(writes) != 1:
                raise invalid("Initial coordination must atomically capture one dispatch receipt.", status=503)
            write = writes[0]
            receipt = CoordinationDispatchReceipt.model_validate(write.value.model_dump(mode="json"))
            if (write.expected_revision is not None or write.scope_ref != binding.scope_ref
                    or write.kind != DISPATCH_KIND
                    or write.ref != dispatch_receipt_ref(operation.ref, effect.ref)
                    or receipt.ref != write.ref or receipt.scope_ref != write.scope_ref
                    or receipt.revision != 1
                    or receipt.receipt_digest != content_digest(receipt.content())
                    or (receipt.operation_ref, receipt.plan_ref, receipt.plan_digest, receipt.effect_ref,
                        receipt.effect_id, receipt.target_epoch, receipt.execution_grant_ref,
                        receipt.authorization_ref, receipt.authorization_digest)
                    != (operation.ref, plan.ref, plan.plan_digest, effect.ref, effect.effect_id,
                        effect.target_epoch, grant.ref, authorization.ref, authorization.authorization_digest)
                    or receipt.source_digest != authorization.owner_grant.source_digest
                    or receipt.configuration_digest != authorization.owner_grant.current_configuration_digest):
                raise invalid("Trusted coordination Write differs from its exact dispatch receipt.", status=503)
        elif writes:
            raise invalid("Post-intent coordination cannot write any provider state.", status=503)
        return actions

    def completion_checks(self, binding, plan, operation, effects, execution_grant, verification_records):
        """Fresh authority plus exact post-dispatch evidence; never permission to send."""
        authorization, status, review = self._checked_authorization(binding, plan, owner_current=False)
        if len(effects) != 1 or operation.effect_refs != (effects[0].ref,):
            raise invalid("Completion must own its single approved acceptance effect.", status=409)
        effect, planned = effects[0], plan.effects[0]
        immutable = (
            "effect_id", "owner", "adapter_ref", "adapter_version", "action",
            "target_binding_ref", "dependency_ids", "precondition", "desired_postcondition_digest",
        )
        now = self._now()
        if (
            operation.scope_ref != binding.scope_ref or operation.state != "running"
            or operation.ref == review.legacy.operation_ref
            or (operation.plan_ref, operation.plan_digest) != (plan.ref, plan.plan_digest)
            or effect.scope_ref != binding.scope_ref or effect.operation_ref != operation.ref
            or effect.ref != "effect:" + operation.ref + ":" + planned.effect_id
            or any(getattr(effect, name) != getattr(planned, name) for name in immutable)
            or effect.target_epoch != planned.precondition.target_epoch + 1
            or effect.state != "verified" or effect.postcondition_digest != effect.desired_postcondition_digest
            or effect.dispatch_at is None or effect.dispatch_at > now
            or execution_grant.scope_ref != binding.scope_ref
            or execution_grant.ref != operation.execution_grant_ref
            or execution_grant.grant_ref != execution_grant.ref
            or execution_grant.approved_plan_ref != plan.ref
            or execution_grant.approved_plan_digest != plan.plan_digest
            or execution_grant.actor_ref != operation.requested_by_ref
            or execution_grant.allowed_effect_refs != operation.effect_refs
            or execution_grant.revocation_status != "current"
            or not execution_grant.not_before <= now < execution_grant.expires_at <= plan.expires_at
        ):
            raise invalid("Completion differs from the exact currently authorized operation.", status=409)
        if (self._record(binding.scope_ref, "operation", operation.ref, OnboardingOperation) != operation
                or self._record(binding.scope_ref, "effect", effect.ref, EffectRecord) != effect
                or self._record(binding.scope_ref, "grant", execution_grant.ref, ExecutionGrantRef)
                != execution_grant):
            raise invalid("Completion records changed before owner verification.", status=409)
        try:
            records = tuple(VerificationRecord.model_validate(value.model_dump(mode="json"))
                            for value in verification_records)
        except (ValueError, TypeError, AttributeError):
            raise invalid("Completion verification does not satisfy its closed owner contract.", status=409) from None
        if (not records or len({value.ref for value in records}) != len(records)
                or {value.ref for value in records} != set(effect.verification_refs)):
            raise invalid("Completion must bind every exact verified-effect record.", status=409)
        required = {value.check_id: value for value in plan.verification_requirements
                    if value.required and value.subject_binding_ref == effect.target_binding_ref}
        for record in records:
            expected = required.get(record.check_id)
            if (record.scope_ref != binding.scope_ref or record.outcome != "passed"
                    or record.subject_ref != effect.target_binding_ref
                    or record.subject_digest != effect.desired_postcondition_digest
                    or not effect.dispatch_at <= record.observed_at <= now < record.expires_at
                    or expected is not None and (
                        record.check_version != expected.check_version
                        or record.subject_digest != expected.subject_digest)
                    or self._record(binding.scope_ref, "verification", record.ref, VerificationRecord) != record):
                raise invalid("Completion verification is stale or belongs to another effect.", status=409)
            self.repository.get_artifact(binding.scope_ref, record.evidence_artifact)
        if not required.keys() <= {value.check_id for value in records}:
            raise invalid("Completion lacks a required exact owner verification.", status=409)
        receipt = self._receipt(binding, plan, operation, effect, execution_grant, authorization)
        plan_status = self._record(binding.scope_ref, "plan-status", "plan-status:" + plan.ref, PlanStatus)
        if (plan_status.plan_ref != plan.ref or plan_status.plan_digest != plan.plan_digest
                or plan_status.operation_ref != operation.ref or plan_status.state != "applying"):
            raise invalid("Completion no longer owns its exact applying plan.", status=409)
        target_ref = target_fence_ref(authorization.acceptance_binding.identity)
        target = self._record(TARGET_SCOPE, "target", target_ref, TargetFence)
        if (target.epoch != effect.target_epoch or target.target_binding_ref != effect.target_binding_ref
                or target.operation_ref is not None or target.effect_ref is not None or target.unresolved):
            raise invalid("Completion no longer owns its exact released acceptance epoch.", status=409)
        state = self._owner(
            "complete", CoordinationCurrentState, binding, review, authorization, plan,
            operation, effects, execution_grant, receipt, records,
        )
        self._check_current_state(binding, plan, review, authorization, state)
        if self._record(binding.scope_ref, STATUS_KIND, status.ref,
                        CoordinationAuthorizationStatus) != status:
            raise invalid("Partition authorization changed during completion verification.", status=409)
        checks = (
            *self._preservation_checks(binding, review), self._infrastructure_check(review),
            Check(binding.scope_ref, "binding", binding.ref, binding.revision),
            Check(binding.scope_ref, REVIEW_KIND, review.ref, review.revision),
            Check(binding.scope_ref, AUTHORIZATION_KIND, authorization.ref, authorization.revision),
            Check(binding.scope_ref, STATUS_KIND, status.ref, status.revision),
            Check(binding.scope_ref, "plan", plan.ref, plan.revision),
            Check(binding.scope_ref, "effect", effect.ref, effect.revision),
            Check(binding.scope_ref, "grant", execution_grant.ref, execution_grant.revision),
            Check(binding.scope_ref, DISPATCH_KIND, receipt.ref, receipt.revision),
            Check(TARGET_SCOPE, "target", target.ref, target.revision),
            *(Check(binding.scope_ref, "verification", value.ref, value.revision) for value in records),
            *self._publication_checks(binding, review, authorization),
        )
        self._check_times(review, authorization, plan)
        final_now = self._now()
        if (not execution_grant.not_before <= final_now < execution_grant.expires_at
                or any(value.expires_at <= final_now for value in records)
                or not fresh(state.observed_at, state.expires_at, final_now)):
            raise invalid("Completion authority expired during the final checks.", status=409)
        return self._unique_checks(checks)
