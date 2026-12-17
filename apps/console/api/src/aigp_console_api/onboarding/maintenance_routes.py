"""Finite owner-only maintenance commands over independently signed packets."""

from __future__ import annotations

from datetime import UTC, datetime

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.coordination import AUTHORIZE_ACTION
from aigp_console_api.onboarding.coordination_maintenance import (
    CONTINUATION_KIND,
    HOLD_KIND,
    RELEASE_KIND,
    CoordinationMaintenanceService,
    MaintenanceContinuation,
    MaintenanceHold,
    MaintenanceRelease,
)
from aigp_console_api.onboarding.maintenance_review import (
    MAINTENANCE_REVIEW_KIND,
    MaintenanceReviewService,
)
from aigp_console_api.onboarding.maintenance_review_contracts import (
    MaintenanceReview,
    MaintenanceReviewPayload,
)
from aigp_console_api.onboarding.routes import PREFIX, Key, Principal
from aigp_console_api.onboarding.service import invalid
from aigp_console_api.onboarding_contracts import ArtifactRef, MutationEnvelope
from aigp_console_api.providers.aws.coordination_maintenance_owner import NativeMaintenanceOwnerPort


class NativeMaintenanceReviewPayload(MaintenanceReviewPayload):
    policy_ref: Reference
    classification_artifact: ArtifactRef


class MaintenanceAcquirePayload(ImmutableSchema):
    policy_ref: Reference
    review_ref: Reference


class MaintenanceReleasePayload(ImmutableSchema):
    policy_ref: Reference
    hold_ref: Reference
    release_artifact: ArtifactRef


class MaintenanceContinuationPayload(ImmutableSchema):
    policy_ref: Reference
    continuation_policy_ref: Reference
    hold_ref: Reference
    continuation_artifact: ArtifactRef


def current_owner_check(onboarding, binding, principal, legacy_scope):
    """Re-read configured IdP grants; a signed proof does not renew a JWT."""
    resolver = getattr(onboarding.authority, "principal_resolver", None)
    if not callable(resolver):
        raise invalid("Current native owner identity is unavailable.", status=503)
    if principal.identity.expires_at is None or principal.identity.expires_at <= datetime.now(UTC):
        raise invalid("Authenticated maintenance owner permission expired.", status=403)
    current = resolver(principal.identity)
    if (current.identity.subject_key != principal.identity.subject_key
            or current.identity.security_domain_id != binding.security_domain_ref
            or current.identity.expires_at is None
            or current.identity.expires_at <= datetime.now(UTC)):
        raise invalid("Current maintenance owner identity changed.", status=403)
    current.require(AUTHORIZE_ACTION, binding.scope_ref)
    current.require("onboarding:read", legacy_scope)
    if AUTHORIZE_ACTION not in current.actions:
        raise invalid("Maintenance requires the finite owner action.", status=403)
    return current


def native_owner_port(onboarding, binding, principal, policy_ref, **packets):
    composition = getattr(onboarding, "application_adapter_composition", None)
    if composition is None:
        raise invalid("An installed native maintenance owner is required.", status=503)
    entry = composition.entry(binding)
    policies = tuple(policy for policy in entry["approved"].maintenance_policies
                     if policy.policy_ref == policy_ref)
    if len(policies) != 1:
        raise invalid("An exact deployment-approved maintenance policy is required.", status=409)
    policy = policies[0]

    def authority_check():
        current = current_owner_check(onboarding, binding, principal, policy.legacy_scope_ref)
        for value in policy.protected_participants:
            current.require("onboarding:read", value.legacy_scope_ref)
        return current

    current = authority_check()
    port = NativeMaintenanceOwnerPort(
        composition, policy, authority_check=authority_check, **packets)
    return composition, current, port


def register_maintenance_routes(app, onboarding):
    @app.post(PREFIX + "/coordination/maintenance/reviews",
              response_model=MaintenanceReview, status_code=201)
    def review(application_ref: str, environment: str,
               body: MutationEnvelope[NativeMaintenanceReviewPayload],
               principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(
            application_ref, environment, principal, action=AUTHORIZE_ACTION)
        composition, current, port = native_owner_port(
            onboarding, binding, principal, body.payload.policy_ref,
            classification_artifact=body.payload.classification_artifact)
        return MaintenanceReviewService(composition.coordination, owner_port=port).create(
            binding, current, idempotency_key, body)

    @app.get(PREFIX + "/coordination/maintenance/reviews/{review_ref}",
             response_model=MaintenanceReview)
    def get_review(application_ref: str, environment: str, review_ref: str, principal: Principal):
        binding = onboarding.resolve_scope(application_ref, environment, principal)
        composition = getattr(onboarding, "application_adapter_composition", None)
        if composition is None:
            raise invalid("An installed native maintenance owner is required.", status=503)
        return MaintenanceReviewService(composition.coordination).get(binding, principal, review_ref)

    @app.post(PREFIX + "/coordination/maintenance/holds",
              response_model=MaintenanceHold, status_code=201)
    def acquire(application_ref: str, environment: str,
                body: MutationEnvelope[MaintenanceAcquirePayload],
                principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(
            application_ref, environment, principal, action=AUTHORIZE_ACTION)
        composition, current, port = native_owner_port(
            onboarding, binding, principal, body.payload.policy_ref)
        action = "onboarding:coordination:maintenance-acquire"
        prior, _, _ = onboarding._existing(
            binding.scope_ref, action, current, idempotency_key, body)
        if prior:
            return onboarding.replay_result(prior, MaintenanceHold)
        reviews = MaintenanceReviewService(composition.coordination)
        selected = reviews.get(binding, current, body.payload.review_ref)
        onboarding._expected(body, selected)
        if (selected.legacy.operation_ref != port.policy.legacy_operation_ref
                or selected.legacy.effect_ref != port.policy.legacy_effect_ref
                or selected.legacy.legacy_scope_ref != port.policy.legacy_scope_ref):
            raise invalid("Maintenance policy differs from the exact classified legacy attempt.", status=409)
        return CoordinationMaintenanceService(composition.coordination, owner_port=port).acquire(
            binding, selected.ref, selected.manifest, review_kind=MAINTENANCE_REVIEW_KIND,
            commit=lambda actions, record: onboarding._commit(
                binding.scope_ref, action, current, idempotency_key, body,
                actions, HOLD_KIND, record))

    @app.post(PREFIX + "/coordination/maintenance/continuations",
              response_model=MaintenanceContinuation, status_code=201)
    def continue_hold(application_ref: str, environment: str,
                      body: MutationEnvelope[MaintenanceContinuationPayload],
                      principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(
            application_ref, environment, principal, action=AUTHORIZE_ACTION)
        composition, current, port = native_owner_port(
            onboarding, binding, principal, body.payload.policy_ref,
            continuation_artifact=body.payload.continuation_artifact,
            continuation_policy_ref=body.payload.continuation_policy_ref)
        action = "onboarding:coordination:maintenance-continue"
        prior, _, _ = onboarding._existing(
            binding.scope_ref, action, current, idempotency_key, body)
        if prior:
            return onboarding.replay_result(prior, MaintenanceContinuation)
        selected = composition.coordination._record(
            binding.scope_ref, HOLD_KIND, body.payload.hold_ref, MaintenanceHold)
        onboarding._expected(body, selected)
        if selected.review_kind != MAINTENANCE_REVIEW_KIND:
            raise invalid("Hosted continuation requires the exact maintenance-only review.", status=409)
        reviewed = MaintenanceReviewService(composition.coordination).get(
            binding, current, selected.review_ref)
        if (reviewed.legacy.operation_ref != port.policy.legacy_operation_ref
                or reviewed.legacy.effect_ref != port.policy.legacy_effect_ref
                or reviewed.legacy.legacy_scope_ref != port.policy.legacy_scope_ref):
            raise invalid("Continuation policy differs from the exact held legacy attempt.", status=409)
        return CoordinationMaintenanceService(composition.coordination, owner_port=port).continue_hold(
            binding, selected.ref, commit=lambda actions, record: onboarding._commit(
                binding.scope_ref, action, current, idempotency_key, body,
                actions, CONTINUATION_KIND, record))

    @app.post(PREFIX + "/coordination/maintenance/releases",
              response_model=MaintenanceRelease, status_code=201)
    def release(application_ref: str, environment: str,
                body: MutationEnvelope[MaintenanceReleasePayload],
                principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(
            application_ref, environment, principal, action=AUTHORIZE_ACTION)
        composition, current, port = native_owner_port(
            onboarding, binding, principal, body.payload.policy_ref,
            release_artifact=body.payload.release_artifact)
        action = "onboarding:coordination:maintenance-release"
        prior, _, _ = onboarding._existing(
            binding.scope_ref, action, current, idempotency_key, body)
        if prior:
            return onboarding.replay_result(prior, MaintenanceRelease)
        selected = composition.coordination._record(
            binding.scope_ref, HOLD_KIND, body.payload.hold_ref, MaintenanceHold)
        onboarding._expected(body, selected)
        if selected.review_kind != MAINTENANCE_REVIEW_KIND:
            raise invalid("Hosted release requires the exact maintenance-only review namespace.", status=409)
        reviews = MaintenanceReviewService(composition.coordination)
        reviewed = reviews.get(binding, current, selected.review_ref)
        if (reviewed.legacy.operation_ref != port.policy.legacy_operation_ref
                or reviewed.legacy.effect_ref != port.policy.legacy_effect_ref
                or reviewed.legacy.legacy_scope_ref != port.policy.legacy_scope_ref):
            raise invalid("Release policy differs from the held legacy attempt.", status=409)
        return CoordinationMaintenanceService(composition.coordination, owner_port=port).release(
            binding, selected.ref, commit=lambda actions, record: onboarding._commit(
                binding.scope_ref, action, current, idempotency_key, body,
                actions, RELEASE_KIND, record))
