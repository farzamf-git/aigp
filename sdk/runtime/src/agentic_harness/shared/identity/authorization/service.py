"""Fail-closed authorization orchestration for every protected boundary."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from uuid import uuid4

from agentic_harness.shared.contracts import TelemetrySink
from agentic_harness.shared.identity.actors.models import ActorBinding
from agentic_harness.shared.identity.audit.evidence import (
    IdentityEvidenceProvider,
    IdentityEvidencePublisher,
)
from agentic_harness.shared.identity.audit.models import AuditEvent
from agentic_harness.shared.identity.audit.ports import AuditSink, MetricSink
from agentic_harness.shared.identity.audit.telemetry import current_trace_ids
from agentic_harness.shared.identity.authorization.models import (
    AuthorizationDecision,
    AuthorizationRequest,
    DecisionEffect,
)
from agentic_harness.shared.identity.authorization.ports import Authorizer
from agentic_harness.shared.identity.config import EnforcementMode
from agentic_harness.shared.identity.delegation.ports import RunAuthorityStore
from agentic_harness.shared.identity.errors import AuditWriteError, AuthorizationDenied

logger = logging.getLogger(__name__)


class NullAuditSink:
    """Explicit development-only sink. Enforced mode should require a durable sink."""

    def write(self, event: AuditEvent) -> None:
        del event


class NullMetricSink:
    """No-op metrics for framework-neutral use."""

    def emit(
        self,
        name: str,
        value: int | float = 1,
        *,
        dimensions: dict[str, str] | None = None,
    ) -> None:
        del name, value, dimensions


# Deny reasons that mean the request reached a protected boundary without the
# identity context that boundary required — the MissingIdentityContext signal.
_MISSING_CONTEXT_REASONS = frozenset(
    {
        "principal_missing",
        "agent_missing",
        "workload_missing",
        "job_missing",
        "authority_missing",
        "authority_version_missing",
    }
)


class StaticAuthorizer:
    """Deterministic authorizer for tests and isolated local development."""

    def __init__(self, effect: DecisionEffect, reason: str = "static_policy") -> None:
        self._effect = effect
        self._reason = reason

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        del request
        return AuthorizationDecision(effect=self._effect, reason=self._reason)


class ContextAuthorizer:
    """Validate the identity layers required at one trust boundary."""

    def __init__(
        self,
        *,
        require_principal: bool = False,
        require_agent: bool = False,
        require_workload: bool = True,
        require_job: bool = False,
        require_authority: bool = False,
        require_authority_version: bool = False,
    ) -> None:
        self._require_principal = require_principal
        self._require_agent = require_agent
        self._require_workload = require_workload
        self._require_job = require_job
        self._require_authority = require_authority
        self._require_authority_version = require_authority_version

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        identity = request.context
        if self._require_principal and identity.principal is None:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="principal_missing")
        if self._require_agent and identity.agent is None:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="agent_missing")
        if self._require_workload and identity.workload is None:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="workload_missing")
        if self._require_job and identity.job is None:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="job_missing")
        if self._require_authority and (identity.job is None or identity.job.authority_id is None):
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="authority_missing")
        if self._require_authority_version and (
            identity.job is None or identity.job.authority_version is None
        ):
            return AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="authority_version_missing",
            )
        return AuthorizationDecision(
            effect=DecisionEffect.ALLOW,
            reason="identity_context_complete",
            determining_policies=("identity-context",),
        )


class CompositeAuthorizer:
    """Require every authorizer to allow; the first deny wins."""

    def __init__(self, *authorizers: Authorizer) -> None:
        self._authorizers = authorizers

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        if not self._authorizers:
            return AuthorizationDecision(
                effect=DecisionEffect.DENY, reason="no_authorizer_configured"
            )
        policies: list[str] = []
        for authorizer in self._authorizers:
            decision = authorizer.authorize(request)
            policies.extend(decision.determining_policies)
            if decision.effect != DecisionEffect.ALLOW:
                return decision
        return AuthorizationDecision(
            effect=DecisionEffect.ALLOW,
            reason="all_authorizers_allowed",
            determining_policies=tuple(dict.fromkeys(policies)),
        )


@dataclass(frozen=True, slots=True)
class AuthorizationRoute:
    """Bind one or more action patterns to an authorizer."""

    action_patterns: tuple[str, ...]
    authorizer: Authorizer

    def matches(self, action: str) -> bool:
        return any(fnmatchcase(action, pattern) for pattern in self.action_patterns)


class RoutingAuthorizer:
    """Select an explicit authorizer by action pattern and deny unknown actions."""

    def __init__(
        self,
        *routes: AuthorizationRoute,
        default_authorizer: Authorizer | None = None,
    ) -> None:
        self._routes = routes
        self._default = default_authorizer

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        for route in self._routes:
            if route.matches(request.action):
                return route.authorizer.authorize(request)
        if self._default is not None:
            return self._default.authorize(request)
        return AuthorizationDecision(
            effect=DecisionEffect.DENY,
            reason="authorization_route_missing",
        )


class RunAuthorityAuthorizer:
    """Validate job/application/action binding against a durable RunAuthority."""

    def __init__(
        self,
        store: RunAuthorityStore,
        *,
        clock=None,
        enforcement_mode: EnforcementMode = EnforcementMode.LOG_ONLY,
        require_exact_version: bool = True,
        bind_initiating_principal: bool = True,
        bind_tenant: bool = True,
        reject_compatibility_bindings: bool = False,
    ) -> None:
        self._store = store
        self._clock = clock or (lambda: datetime.now(UTC))
        self._require_exact_version = require_exact_version
        self._bind_initiating_principal = bind_initiating_principal
        self._bind_tenant = bind_tenant
        # Legacy authorities represented agents and workloads as independent
        # lists. Reading them materializes a Cartesian product whose pairings
        # cannot be proven. ENFORCE must therefore reject them regardless of a
        # caller's migration setting; LOG_ONLY remains the explicit migration
        # path while records are rotated to exact ActorScopedGrant bindings.
        self._reject_compatibility_bindings = (
            enforcement_mode == EnforcementMode.ENFORCE or reject_compatibility_bindings
        )

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        identity = request.context
        if identity.job is None or identity.job.authority_id is None:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="authority_missing")
        if self._require_exact_version and identity.job.authority_version is None:
            return AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="authority_version_missing",
            )
        authority = self._store.get(identity.job.authority_id)
        if authority is None:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="authority_not_found")
        if (
            identity.job.authority_version is not None
            and authority.authority_version != identity.job.authority_version
        ):
            return AuthorizationDecision(
                effect=DecisionEffect.DENY, reason="authority_version_stale"
            )
        if authority.job_id != identity.job.job_id:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="job_mismatch")
        if identity.job.application_id and authority.application_id != identity.job.application_id:
            return AuthorizationDecision(effect=DecisionEffect.DENY, reason="application_mismatch")
        principal = identity.principal
        if (
            self._bind_initiating_principal
            and principal is not None
            and principal.subject_key != authority.initiating_principal_key
        ):
            return AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="initiating_principal_mismatch",
            )
        if (
            self._bind_tenant
            and principal is not None
            and principal.tenant_id != authority.tenant_id
        ):
            return AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="tenant_mismatch",
            )
        if self._reject_compatibility_bindings and any(
            binding.compatibility_binding for binding in authority.actor_bindings
        ):
            return AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="legacy_actor_binding_rejected",
                policy_version=authority.policy_version,
            )
        agent_id = identity.agent.agent_id if identity.agent else None
        workload_id = identity.workload.workload_id if identity.workload else None
        actor_binding = ActorBinding.from_identities(identity.agent, identity.workload)
        if not authority.permits(
            agent_id=agent_id,
            workload_id=workload_id,
            actor_binding=actor_binding,
            action=request.action,
            resource=request.resource,
            now=self._clock(),
        ):
            return AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="authority_scope_or_state_denied",
                policy_version=authority.policy_version,
            )
        return AuthorizationDecision(
            effect=DecisionEffect.ALLOW,
            reason="run_authority_allowed",
            policy_version=authority.policy_version,
            determining_policies=("run-authority",),
        )


class IdentityService:
    """One policy/audit seam used at every trust boundary."""

    def __init__(
        self,
        *,
        mode: EnforcementMode,
        authorizer: Authorizer | None = None,
        audit_sink: AuditSink | None = None,
        metric_sink: MetricSink | None = None,
        audit_required: bool = True,
        evidence_provider: IdentityEvidenceProvider | None = None,
        telemetry_sink: TelemetrySink | None = None,
    ) -> None:
        self.mode = mode
        self._authorizer = authorizer
        self._audit_sink = audit_sink or NullAuditSink()
        self._metric_sink = metric_sink or NullMetricSink()
        self._audit_required = audit_required
        self._evidence_provider = evidence_provider or IdentityEvidenceProvider()
        self._evidence_publisher = IdentityEvidencePublisher(telemetry_sink=telemetry_sink)

    def authorize(self, request: AuthorizationRequest) -> AuthorizationDecision:
        """Evaluate, audit, and enforce one decision."""
        if self.mode == EnforcementMode.DISABLED:
            decision = AuthorizationDecision(
                effect=DecisionEffect.NOT_APPLICABLE,
                reason="identity_enforcement_disabled",
                enforced=False,
            )
        elif self._authorizer is None:
            decision = AuthorizationDecision(
                effect=DecisionEffect.DENY,
                reason="authorizer_unconfigured",
                enforced=self.mode == EnforcementMode.ENFORCE,
            )
        else:
            raw = self._authorizer.authorize(request)
            decision = raw.model_copy(update={"enforced": self.mode == EnforcementMode.ENFORCE})

        audit_event = self._audit(request, decision)
        self._emit_telemetry(request, decision, audit_event=audit_event)
        self._metric_sink.emit(
            "AuthorizationDecisions",
            dimensions={"outcome": decision.effect.value},
        )
        if request.context.workload is None:
            self._metric_sink.emit("MissingWorkloadIdentity")
        if decision.reason in _MISSING_CONTEXT_REASONS:
            # Publisher for the MissingIdentityContext alarm: a protected boundary
            # executed without the identity context the authorizer required.
            self._metric_sink.emit("MissingIdentityContext")
        if decision.reason in {"job_missing", "authority_missing", "authority_version_missing"}:
            self._metric_sink.emit(
                "MissingJobAuthority",
                dimensions={"reason": decision.reason},
            )
        # Decision flip: in log-only a deny is recorded but NOT blocked — that is a
        # decision that WOULD block in enforce. Track it so the log_only→enforce
        # cutover risk is observable before flipping the mode.
        if self.mode == EnforcementMode.LOG_ONLY and decision.effect == DecisionEffect.DENY:
            self._metric_sink.emit(
                "DecisionFlip",
                dimensions={"reason": decision.reason},
            )
        if self.mode == EnforcementMode.ENFORCE and decision.effect != DecisionEffect.ALLOW:
            raise AuthorizationDenied(decision.reason, decision_id=decision.decision_id)
        return decision

    def _audit(
        self,
        request: AuthorizationRequest,
        decision: AuthorizationDecision,
    ) -> AuditEvent:
        identity = request.context
        trace_id, span_id = current_trace_ids()
        event = AuditEvent(
            event_type="authorization_decision",
            principal_key=identity.principal.subject_key if identity.principal else None,
            principal_type=(
                identity.principal.principal_type.value if identity.principal else None
            ),
            agent_id=identity.agent.agent_id if identity.agent else None,
            agent_version=identity.agent.agent_version if identity.agent else None,
            workload_id=identity.workload.workload_id if identity.workload else None,
            authority_id=identity.job.authority_id if identity.job else None,
            authority_version=identity.job.authority_version if identity.job else None,
            job_id=identity.job.job_id if identity.job else None,
            action=request.action,
            resource_type=request.resource_type,
            resource_key=request.resource_id,
            outcome=decision.effect.value,
            reason_class=decision.reason,
            decision_id=decision.decision_id,
            policy_version=decision.policy_version,
            request_id=identity.request_id,
            trace_id=trace_id,
            span_id=span_id,
            attributes={
                "enforced": decision.enforced,
                **(
                    {
                        "identity_provider": (
                            identity.principal.identity_provider.value
                            if identity.principal.identity_provider
                            else "unspecified"
                        )
                    }
                    if identity.principal
                    else {}
                ),
                **(
                    {
                        "security_domain_id": request.resource_context.security_domain_id,
                        "resource_classification": request.resource_context.classification,
                    }
                    if request.resource_context
                    else {}
                ),
                **(
                    {
                        "risk_band": request.invocation_context.risk_band,
                        "source_class": request.invocation_context.source_class,
                    }
                    if request.invocation_context
                    else {}
                ),
            },
        )
        try:
            self._audit_sink.write(event)
        except Exception as exc:
            self._metric_sink.emit("AuditWriteFailures")
            logger.exception(
                "authorization audit write failed",
                extra={
                    "identity_action": request.action,
                    "identity_resource_type": request.resource_type,
                    "identity_decision_id": decision.decision_id,
                },
            )
            if self._audit_required and self.mode == EnforcementMode.ENFORCE:
                raise AuditWriteError("required authorization audit write failed") from exc
        return event

    def _emit_telemetry(
        self,
        request: AuthorizationRequest,
        decision: AuthorizationDecision,
        *,
        audit_event: AuditEvent,
    ) -> None:
        if not self._evidence_publisher.telemetry_configured:
            return
        try:
            evidence = self._evidence_provider.authorization_decision(
                request,
                decision,
                audit_event=audit_event,
            )
            published = self._evidence_publisher.telemetry(evidence)
        except Exception:  # noqa: BLE001 - evidence projection is operational only.
            logger.exception(
                "identity evidence projection failed",
                extra={
                    "identity_action": request.action,
                    "identity_resource_type": request.resource_type,
                },
            )
            published = False
        if not published:
            self._metric_sink.emit("TelemetryWriteFailures")


def new_decision_id() -> str:
    """Return an opaque decision identifier for host-provided authorizers."""
    return str(uuid4())
