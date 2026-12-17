"""Finite, scoped review and owner authorization commands for new acceptance."""

from __future__ import annotations

from aigp_console_api.contracts import Reference
from aigp_console_api.onboarding.coordination import CoordinationService
from aigp_console_api.onboarding.coordination_contracts import (
    CoordinationAuthorization,
    CoordinationAuthorizationStatus,
    CoordinationAuthorizePayload,
    CoordinationReview,
    CoordinationReviewPayload,
    CoordinationRevokePayload,
)
from aigp_console_api.onboarding.routes import PREFIX, Key, Principal
from aigp_console_api.onboarding_contracts import (
    MutationEnvelope,
    PlanCreatePayload,
    PlanProjection,
)
from aigp_console_api.providers.aws.coordination_nonacceptance_owner import (
    NativeNonAcceptancePermission,
    NativeNonAcceptancePublicationPayload,
)
from aigp_console_api.providers.aws.coordination_owner import (
    NativeCoordinationPublicationPayload,
    NativeCoordinationPublishedEvidence,
)


class CoordinationPlanCreatePayload(PlanCreatePayload):
    """Additive endpoint contract; the immutable historical plan wire is unchanged."""

    coordination_review_ref: Reference


def register_coordination_routes(app, onboarding):
    def selected():
        # A local/unconfigured host fails closed at the owner port. It does not
        # substitute permissive development ownership for missing native proof.
        service = getattr(onboarding, "coordination_service", None)
        return service if service is not None else CoordinationService(onboarding)

    @app.post(PREFIX + "/coordination/owner-evidence",
              response_model=NativeCoordinationPublishedEvidence, status_code=201)
    def publish(application_ref: str, environment: str,
                body: MutationEnvelope[NativeCoordinationPublicationPayload],
                principal: Principal, idempotency_key: Key):
        from aigp_console_api.onboarding.service import invalid
        binding = onboarding.resolve_scope(
            application_ref, environment, principal, action="onboarding:fence:authorize")
        composition = getattr(onboarding, "application_adapter_composition", None)
        if composition is None:
            raise invalid("A deployment-approved native owner proof port is required.", status=503)
        return composition.coordination_owner.publish(binding, principal, idempotency_key, body)

    @app.post(PREFIX + "/coordination/nonacceptance-permissions",
              response_model=NativeNonAcceptancePermission, status_code=201)
    def publish_nonacceptance(application_ref: str, environment: str,
                             body: MutationEnvelope[NativeNonAcceptancePublicationPayload],
                             principal: Principal, idempotency_key: Key):
        from aigp_console_api.onboarding.service import invalid
        binding = onboarding.resolve_scope(application_ref, environment, principal, action="onboarding:fence:authorize")
        composition = getattr(onboarding, "application_adapter_composition", None)
        if composition is None:
            raise invalid("A deployment-approved native owner port is required.", status=503)
        return composition.coordination_owner.publish_nonacceptance(binding, principal, idempotency_key, body)

    @app.post(PREFIX + "/coordination/nonacceptance-permissions/{permission_ref}/revoke",
              response_model=NativeNonAcceptancePermission)
    def revoke_nonacceptance(application_ref: str, environment: str, permission_ref: str,
                            body: MutationEnvelope[CoordinationRevokePayload],
                            principal: Principal, idempotency_key: Key):
        from aigp_console_api.onboarding.service import invalid
        binding = onboarding.resolve_scope(application_ref, environment, principal, action="onboarding:fence:authorize")
        composition = getattr(onboarding, "application_adapter_composition", None)
        if composition is None:
            raise invalid("A deployment-approved native owner port is required.", status=503)
        return composition.coordination_owner.revoke_nonacceptance(
            binding, principal, permission_ref, idempotency_key, body)

    @app.post(PREFIX + "/coordination/reviews", response_model=CoordinationReview, status_code=201)
    def review(application_ref: str, environment: str,
               body: MutationEnvelope[CoordinationReviewPayload], principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(application_ref, environment, principal, action="onboarding:plan")
        return selected().create_review(binding, principal, idempotency_key, body)

    @app.get(PREFIX + "/coordination/reviews/{review_ref}", response_model=CoordinationReview)
    def get_review(application_ref: str, environment: str, review_ref: str, principal: Principal):
        binding = onboarding.resolve_scope(application_ref, environment, principal)
        return selected().get_review(binding, principal, review_ref)

    @app.post(PREFIX + "/coordination/plans", response_model=PlanProjection, status_code=201)
    def plan(application_ref: str, environment: str,
             body: MutationEnvelope[CoordinationPlanCreatePayload], principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(application_ref, environment, principal, action="onboarding:plan")
        selected().get_review(binding, principal, body.payload.coordination_review_ref)
        # Keep the original envelope for idempotency; the selected immutable
        # review becomes a normal plan read-set subject through the native host.
        return onboarding.create_plan(binding, principal, idempotency_key, body, required_purpose="activation")

    @app.post(PREFIX + "/coordination/authorizations", response_model=CoordinationAuthorization, status_code=201)
    def authorize(application_ref: str, environment: str,
                  body: MutationEnvelope[CoordinationAuthorizePayload], principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(application_ref, environment, principal,
                                           action="onboarding:fence:authorize")
        return selected().authorize_acceptance(binding, principal, idempotency_key, body)

    @app.post(PREFIX + "/coordination/authorizations/{authorization_ref}/revoke",
              response_model=CoordinationAuthorizationStatus)
    def revoke(application_ref: str, environment: str, authorization_ref: str,
               body: MutationEnvelope[CoordinationRevokePayload], principal: Principal, idempotency_key: Key):
        binding = onboarding.resolve_scope(application_ref, environment, principal,
                                           action="onboarding:fence:authorize")
        return selected().revoke_authorization(binding, principal, authorization_ref, idempotency_key, body)
