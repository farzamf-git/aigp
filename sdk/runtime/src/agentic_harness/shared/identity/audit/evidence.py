"""Privacy-safe identity evidence projected through shared contracts.

Identity owns the meaning of principal, agent, workload, delegation, and
authorization evidence.  This module exposes those facts without coupling the
package to an observability implementation or leaking source identifiers.

Raw identifiers are handed only to an injected ``ReferenceFactory``.  The
resulting ``SafeReference`` values and bounded classifications can then be sent
to a generic telemetry or audit sink.  The generic audit channel is useful for
cross-capability evidence, but it does not replace Identity's domain ``AuditEvent``
or its fail-closed durable audit requirement.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Final
from uuid import uuid4

from agentic_harness.shared.contracts import (
    AuditSink as EvidenceAuditSink,
)
from agentic_harness.shared.contracts import (
    EvidenceEnvelope,
    EvidenceValue,
    ReferenceFactory,
    SafeReference,
    TelemetrySink,
)
from agentic_harness.shared.identity.audit.models import AuditEvent
from agentic_harness.shared.identity.authorization.models import (
    AuthorizationDecision,
    AuthorizationRequest,
)
from agentic_harness.shared.identity.context import IdentityContext

logger = logging.getLogger(__name__)

_PRODUCER: Final = "agentic.identity"
_CLASSIFICATION_PATTERN: Final = re.compile(r"^[A-Za-z0-9_.:/+@-]{1,128}$")
_REFERENCE_FIELD_BY_PURPOSE: Final[dict[str, str]] = {
    "identity.principal": "identity_principal_ref",
    "identity.security-domain": "identity_security_domain_ref",
    "identity.provider-tenant": "identity_provider_tenant_ref",
    "identity.agent": "identity_agent_ref",
    "identity.runtime": "identity_runtime_ref",
    "identity.release": "identity_release_ref",
    "identity.workload": "identity_workload_ref",
    "identity.workload-role": "identity_workload_role_ref",
    "identity.agentcore-workload": "identity_agentcore_workload_ref",
    "identity.job": "identity_job_ref",
    "identity.application": "identity_application_ref",
    "identity.authority": "identity_authority_ref",
    "identity.policy-session": "identity_policy_session_ref",
    "identity.request": "identity_request_ref",
    "identity.delegation": "identity_delegation_ref",
    "identity.decision": "identity_decision_ref",
    "identity.policy": "identity_policy_ref",
    "identity.resource": "identity_resource_ref",
    "identity.audit-event": "identity_audit_event_ref",
}


class IdentityEvidenceProvider:
    """Project Identity-owned facts into generic, privacy-safe evidence.

    A reference factory is optional so callers can emit low-cardinality
    classifications without linkable identifiers.  Consumers that need
    end-to-end joins inject a keyed, purpose-separated factory supplied by
    their composition layer.
    """

    def __init__(self, reference_factory: ReferenceFactory | None = None) -> None:
        self._reference_factory = reference_factory

    def context(
        self,
        identity: IdentityContext | None,
        *,
        event_type: str = "identity.context",
    ) -> EvidenceEnvelope:
        """Return canonical evidence for the four identity levels."""

        references, attributes = self._project_context(identity)
        return self._envelope(
            event_type=event_type,
            references=references,
            attributes=attributes,
        )

    def authorization_decision(
        self,
        request: AuthorizationRequest,
        decision: AuthorizationDecision,
        *,
        audit_event: AuditEvent | None = None,
    ) -> EvidenceEnvelope:
        """Return safe evidence for one authorization decision."""

        references, attributes = self._project_context(request.context)
        references.extend(
            self._references(
                (
                    ("identity.decision", "authorization-decision", decision.decision_id),
                    ("identity.policy", "policy", decision.policy_version),
                    (
                        "identity.resource",
                        "resource",
                        f"{request.resource_type}:{request.resource_id}",
                    ),
                    (
                        "identity.audit-event",
                        "audit-event",
                        audit_event.event_id if audit_event else None,
                    ),
                )
            )
        )
        attributes.update(
            {
                "identity_action": self._classification(request.action),
                "identity_resource_type": self._classification(request.resource_type),
                "identity_decision_effect": decision.effect.value,
                "identity_decision_reason": self._classification(decision.reason),
                "identity_decision_enforced": decision.enforced,
                "identity_determining_policy_count": len(decision.determining_policies),
            }
        )
        if request.invocation_context is not None:
            attributes.update(
                {
                    "identity_risk_band": self._classification(
                        request.invocation_context.risk_band
                    ),
                    "identity_source_class": self._classification(
                        request.invocation_context.source_class
                    ),
                }
            )
        return self._envelope(
            event_type=(
                "identity.authorization.allowed"
                if decision.effect.value == "ALLOW"
                else "identity.authorization.denied"
            ),
            references=references,
            attributes=attributes,
            occurred_at=decision.decided_at,
        )

    def response_release(
        self,
        request: AuthorizationRequest,
        decision: AuthorizationDecision,
        *,
        audit_event: AuditEvent | None = None,
    ) -> EvidenceEnvelope:
        """Return authorization evidence for releasing a response.

        The caller remains responsible for enforcing ``decision`` and for
        writing Identity's durable domain audit.  This helper only projects the
        already-made release decision into the shared evidence contract.
        """

        evidence = self.authorization_decision(
            request,
            decision,
            audit_event=audit_event,
        )
        return evidence.model_copy(
            update={
                "event_type": (
                    "identity.response-release.allowed"
                    if decision.effect.value == "ALLOW"
                    else "identity.response-release.denied"
                )
            }
        )

    def flat_fields(self, evidence: EvidenceEnvelope) -> dict[str, EvidenceValue]:
        """Flatten one envelope for compatibility log/span adapters."""

        fields = {attribute.name: attribute.value for attribute in evidence.attributes}
        for reference in evidence.references:
            field = _REFERENCE_FIELD_BY_PURPOSE.get(reference.purpose)
            if field is not None:
                fields[field] = reference.value
        return fields

    def _project_context(
        self,
        identity: IdentityContext | None,
    ) -> tuple[list[SafeReference], dict[str, EvidenceValue]]:
        if identity is None:
            return [], {}

        references: list[SafeReference] = []
        attributes: dict[str, EvidenceValue] = {}
        if identity.principal is not None:
            principal = identity.principal
            references.extend(
                self._references(
                    (
                        ("identity.principal", "principal", principal.subject_key),
                        (
                            "identity.security-domain",
                            "security-domain",
                            principal.security_domain_id,
                        ),
                        (
                            "identity.provider-tenant",
                            "provider-tenant",
                            principal.provider_tenant_id,
                        ),
                    )
                )
            )
            attributes.update(
                {
                    "identity_principal_type": principal.principal_type.value,
                    "identity_provider": (
                        principal.identity_provider.value
                        if principal.identity_provider is not None
                        else None
                    ),
                    "identity_auth_method": self._classification(principal.auth_method),
                    "identity_auth_strength": self._classification(principal.auth_strength),
                }
            )
        if identity.agent is not None:
            agent = identity.agent
            references.extend(
                self._references(
                    (
                        ("identity.agent", "agent", agent.agent_id),
                        (
                            "identity.runtime",
                            "runtime",
                            (
                                agent.runtime_arn
                                if identity.workload is None
                                or identity.workload.runtime_arn is None
                                else None
                            ),
                        ),
                        ("identity.release", "release", agent.release_id),
                    )
                )
            )
            attributes.update(
                {
                    "identity_agent_version": self._classification(agent.agent_version),
                    "identity_capability_count": len(agent.capabilities),
                }
            )
        if identity.workload is not None:
            workload = identity.workload
            references.extend(
                self._references(
                    (
                        ("identity.workload", "workload", workload.workload_id),
                        ("identity.runtime", "runtime", workload.runtime_arn),
                        ("identity.workload-role", "iam-role", workload.role_arn),
                        (
                            "identity.agentcore-workload",
                            "agentcore-workload",
                            workload.agentcore_workload_arn,
                        ),
                    )
                )
            )
            attributes.update(
                {
                    "identity_workload_kind": workload.kind.value,
                    "identity_environment": self._classification(workload.environment),
                    "identity_region": self._classification(workload.region),
                    "identity_attestation_source": self._classification(
                        workload.attestation_source
                    ),
                }
            )
        if identity.job is not None:
            job = identity.job
            references.extend(
                self._references(
                    (
                        ("identity.job", "job", job.job_id),
                        ("identity.application", "application", job.application_id),
                        ("identity.authority", "authority", job.authority_id),
                        (
                            "identity.policy-session",
                            "policy-session",
                            job.policy_session_id,
                        ),
                    )
                )
            )
            attributes["identity_authority_version"] = job.authority_version
        references.extend(
            self._references(
                (
                    ("identity.request", "request", identity.request_id),
                    ("identity.delegation", "delegation", identity.delegation_ref),
                )
            )
        )
        return references, {key: value for key, value in attributes.items() if value is not None}

    def _references(
        self,
        definitions: tuple[tuple[str, str, str | None], ...],
    ) -> list[SafeReference]:
        if self._reference_factory is None:
            return []
        references: list[SafeReference] = []
        for purpose, kind, value in definitions:
            if value is None:
                continue
            references.append(
                self._reference_factory.reference(
                    purpose=purpose,
                    kind=kind,
                    value=value,
                )
            )
        return references

    @staticmethod
    def _classification(value: str | None) -> str | None:
        if value is None:
            return None
        return value if _CLASSIFICATION_PATTERN.fullmatch(value) else "unclassified"

    @staticmethod
    def _envelope(
        *,
        event_type: str,
        references: list[SafeReference],
        attributes: Mapping[str, EvidenceValue],
        occurred_at=None,
    ) -> EvidenceEnvelope:
        values = {
            "event_id": f"evt_{uuid4().hex}",
            "event_type": event_type,
            "producer": _PRODUCER,
            "references": tuple(dict.fromkeys(references)),
            "attributes": attributes,
        }
        if occurred_at is not None:
            values["occurred_at"] = occurred_at
        return EvidenceEnvelope.from_mapping(**values)


class IdentityEvidencePublisher:
    """Publish shared identity evidence without owning domain audit policy."""

    def __init__(
        self,
        *,
        telemetry_sink: TelemetrySink | None = None,
        audit_sink: EvidenceAuditSink | None = None,
    ) -> None:
        self._telemetry_sink = telemetry_sink
        self._audit_sink = audit_sink

    def telemetry(self, evidence: EvidenceEnvelope) -> bool:
        """Best-effort telemetry publication; return whether it succeeded."""

        if self._telemetry_sink is None:
            return False
        try:
            self._telemetry_sink.event(evidence)
        except Exception:  # noqa: BLE001 - telemetry cannot break authorization.
            logger.exception(
                "identity evidence telemetry write failed",
                extra={"identity_evidence_event_type": evidence.event_type},
            )
            return False
        return True

    @property
    def telemetry_configured(self) -> bool:
        """Return whether an operational telemetry destination was injected."""

        return self._telemetry_sink is not None

    def audit(self, evidence: EvidenceEnvelope) -> None:
        """Append generic evidence durably, propagating any sink failure."""

        if self._audit_sink is None:
            raise RuntimeError("identity evidence audit sink is not configured")
        self._audit_sink.append(evidence)


__all__ = [
    "IdentityEvidenceProvider",
    "IdentityEvidencePublisher",
]
