"""Identity and policy adapters for governed context-source access."""

from __future__ import annotations

from collections.abc import Callable

from agentic_harness.shared.context.sources import (
    ContextSourceAuthorization,
    ContextSourceDefinition,
    ContextSourceQuery,
    TrustedContextScope,
)
from agentic_harness.shared.contracts import SafeReference
from agentic_harness.shared.identity import (
    AuthorizationRequest,
    IdentityContext,
    IdentityService,
    ResourceContext,
    current_identity,
)

type IdentityProvider = Callable[[], IdentityContext | None]
type SafeReferenceFactory = Callable[[str, str, str, str], SafeReference]


class IdentityContextSourceAuthorizer:
    """Map source access to the shared Identity/Policy authorization boundary."""

    def __init__(
        self,
        identity_service: IdentityService,
        *,
        identity_provider: IdentityProvider | None = None,
    ) -> None:
        self._identity_service = identity_service
        self._identity_provider = identity_provider or current_identity

    def authorize(
        self,
        definition: ContextSourceDefinition,
        request: ContextSourceQuery,
        scope: TrustedContextScope,
    ) -> ContextSourceAuthorization:
        identity = self._identity_provider()
        if identity is None:
            return ContextSourceAuthorization(
                allowed=False,
                decision_ref="identity-context-missing",
                reason_code="identity_context_missing",
            )
        try:
            decision = self._identity_service.authorize(
                AuthorizationRequest(
                    context=identity,
                    action=f"context:source:{request.operation}",
                    resource_type="ContextSource",
                    resource_id=definition.source_id,
                    resource_context=ResourceContext(
                        resource_type="ContextSource",
                        resource_id=definition.source_id,
                        security_domain_id=(
                            identity.principal.security_domain_id
                            if identity.principal is not None
                            else None
                        ),
                        tenant_id=(
                            identity.principal.tenant_id
                            if identity.principal is not None
                            else None
                        ),
                        contract_version=definition.version,
                        attributes={
                            "provider": definition.provider.value,
                            "profile": definition.profile.value,
                            "purpose": request.purpose,
                            "destination": request.destination,
                            "operational_access": definition.operational_access,
                        },
                    ),
                    attributes={
                        "purpose": request.purpose,
                        "destination": request.destination,
                        "profile": definition.profile.value,
                        "authority_version": scope.authority_version,
                    },
                )
            )
        except Exception as exc:
            decision_id = getattr(exc, "decision_id", None) or "identity-denied"
            reason = getattr(exc, "reason", None) or "authorization_denied"
            return ContextSourceAuthorization(
                allowed=False,
                decision_ref=str(decision_id),
                reason_code=str(reason),
            )
        return ContextSourceAuthorization(
            allowed=decision.permitted,
            decision_ref=decision.decision_id,
            reason_code=decision.reason,
        )


class IdentityContextScopeResolver:
    """Derive opaque source scope from all available identity layers."""

    def __init__(
        self,
        reference_factory: SafeReferenceFactory,
        *,
        identity_provider: IdentityProvider | None = None,
    ) -> None:
        self._reference_factory = reference_factory
        self._identity_provider = identity_provider or current_identity

    def resolve(self, *, purpose: str = "context.source") -> TrustedContextScope:
        identity = self._identity_provider()
        if (
            identity is None
            or identity.agent is None
            or identity.workload is None
            or identity.job is None
            or not identity.job.authority_id
            or identity.job.authority_version is None
        ):
            raise PermissionError(
                "context source scope requires agent, workload, job, and authority identity"
            )
        principal = identity.principal
        security_domain = (
            principal.security_domain_id if principal is not None else "workload-only"
        )
        tenant = principal.tenant_id if principal is not None else "workload-only"

        def ref(kind: str, value: str) -> SafeReference:
            return self._reference_factory(kind, purpose, value, security_domain)

        return TrustedContextScope(
            security_domain_ref=ref("security-domain", security_domain),
            tenant_ref=ref("tenant", tenant),
            principal_ref=(
                ref("principal", principal.subject_key) if principal is not None else None
            ),
            agent_ref=ref("agent", identity.agent.agent_id),
            workload_ref=ref("workload", identity.workload.workload_id),
            job_ref=ref("job", identity.job.job_id),
            authority_ref=ref("authority", identity.job.authority_id),
            authority_version=identity.job.authority_version,
        )


__all__ = [
    "IdentityContextSourceAuthorizer",
    "IdentityContextScopeResolver",
    "IdentityProvider",
    "SafeReferenceFactory",
]
