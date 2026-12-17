"""Identity capability adapter for exact RAG authorization."""

from __future__ import annotations

from collections.abc import Callable
from uuid import uuid4

from agentic_harness.execution.rag.governance import (
    RAGAction,
    RAGAuthorizationDecision,
    RAGAuthorizationRequest,
)
from agentic_harness.shared.identity import (
    AuthorizationDenied,
    AuthorizationRequest,
    DecisionEffect,
    IdentityContext,
    IdentityService,
    InvocationContext,
    ResourceContext,
    current_identity,
)

IdentityProvider = Callable[[], IdentityContext | None]


class IdentityRAGAuthorizer:
    """Map one exact RAG operation onto the shared Identity policy boundary.

    The adapter deliberately requires all four identity layers and verifies
    that the trusted RAG scope is bound to the task-local identity before
    delegating to ``IdentityService``. Disabled, log-only deny, missing, stale,
    or mismatched identity state is denied at this protected boundary.
    """

    def __init__(
        self,
        identity_service: IdentityService,
        *,
        identity_provider: IdentityProvider | None = None,
    ) -> None:
        self._identity_service = identity_service
        self._identity_provider = identity_provider or current_identity

    def authorize(self, request: RAGAuthorizationRequest) -> RAGAuthorizationDecision:
        """Authorize an exact corpus or source-content operation, fail closed."""

        identity = self._identity_provider()
        if identity is None or not _identity_matches(identity, request):
            return _denied(request)

        resource_id = _resource_id(request)
        resource_context = ResourceContext(
            resource_type="knowledge",
            resource_id=resource_id,
            security_domain_id=request.security_domain_ref,
            tenant_id=request.tenant_ref,
            attributes={
                "corpus_alias": request.effective_corpus_alias,
                "purpose": request.purpose,
                "requested_corpus_alias": request.requested_corpus_alias,
                "requested_purpose": request.requested_purpose,
                **({"source_ref": request.source_ref} if request.source_ref else {}),
                **({"citation_ref": request.citation_ref} if request.citation_ref else {}),
            },
        )
        authorization_request = AuthorizationRequest(
            context=identity,
            action=request.action.value,
            resource_type=resource_context.resource_type,
            resource_id=resource_context.resource_id,
            resource_context=resource_context,
            invocation_context=InvocationContext(
                request_id=identity.request_id,
                policy_session_id=(
                    identity.job.policy_session_id if identity.job is not None else None
                ),
                expected_resource_version=request.authority_version,
            ),
            attributes={
                "security_domain_ref": request.security_domain_ref,
                "purpose": request.purpose,
                **({"tenant_ref": request.tenant_ref} if request.tenant_ref else {}),
            },
        )
        try:
            decision = self._identity_service.authorize(authorization_request)
        except AuthorizationDenied as exc:
            return RAGAuthorizationDecision(
                allowed=False,
                decision_ref=exc.decision_id or f"rag-deny-{uuid4().hex}",
                authority_ref=request.authority_ref,
                authority_version=request.authority_version,
            )
        except Exception:
            return _denied(request)

        return RAGAuthorizationDecision(
            allowed=decision.effect is DecisionEffect.ALLOW,
            decision_ref=decision.decision_id,
            authority_ref=request.authority_ref,
            authority_version=request.authority_version,
            policy_version=decision.policy_version,
        )


def _identity_matches(
    identity: IdentityContext,
    request: RAGAuthorizationRequest,
) -> bool:
    principal = identity.principal
    agent = identity.agent
    workload = identity.workload
    job = identity.job
    if principal is None or agent is None or workload is None or job is None:
        return False
    if (
        principal.subject_key != request.principal_ref
        or principal.security_domain_id != request.security_domain_ref
        or agent.agent_id != request.agent_ref
        or workload.workload_id != request.workload_ref
        or job.application_id != request.application_ref
        or job.job_id != request.application_job_ref
        or job.authority_id != request.authority_ref
        or job.authority_version != request.authority_version
    ):
        return False
    return request.tenant_ref is None or principal.tenant_id == request.tenant_ref


def _resource_id(request: RAGAuthorizationRequest) -> str:
    if request.action is RAGAction.RETRIEVE:
        return f"corpus/{request.effective_corpus_alias}"
    if request.source_ref is None:
        return f"corpus/{request.effective_corpus_alias}/source/missing"
    return f"corpus/{request.effective_corpus_alias}/source/{request.source_ref}"


def _denied(request: RAGAuthorizationRequest) -> RAGAuthorizationDecision:
    return RAGAuthorizationDecision(
        allowed=False,
        decision_ref=f"rag-deny-{uuid4().hex}",
        authority_ref=request.authority_ref,
        authority_version=request.authority_version,
    )


__all__ = ["IdentityProvider", "IdentityRAGAuthorizer"]
