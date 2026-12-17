"""Canonical event catalog retained until event ownership is decentralized."""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType
from typing import Final

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.observability.instrumentation.models import (
    EventDefinition,
    EventSeverity,
    TelemetryValue,
)


class CanonicalEventName(StrEnum):
    """Stable event names shared across independently reusable AIGP modules."""

    IDENTITY_AUTHENTICATION_SUCCEEDED = "identity.authentication.succeeded"
    IDENTITY_AUTHENTICATION_FAILED = "identity.authentication.failed"
    IDENTITY_PRINCIPAL_NORMALIZED = "identity.principal.normalized"
    IDENTITY_WORKLOAD_ATTESTED = "identity.workload.attested"
    IDENTITY_ACTOR_BINDING_SUCCEEDED = "identity.actor_binding.succeeded"
    IDENTITY_ACTOR_BINDING_FAILED = "identity.actor_binding.failed"
    IDENTITY_AUTHORITY_ISSUED = "identity.authority.issued"
    IDENTITY_AUTHORITY_REVALIDATED = "identity.authority.revalidated"
    IDENTITY_AUTHORITY_REVOKED = "identity.authority.revoked"
    IDENTITY_DELEGATION_CREATED = "identity.delegation.created"
    IDENTITY_DELEGATION_REJECTED = "identity.delegation.rejected"
    AUTHORIZATION_EVALUATED = "authorization.evaluated"
    AUTHORIZATION_ALLOWED = "authorization.allowed"
    AUTHORIZATION_DENIED = "authorization.denied"
    AUTHORIZATION_AUDIT_PERSISTED = "authorization.audit.persisted"
    CREDENTIAL_EXCHANGE_STARTED = "credential.exchange.started"
    CREDENTIAL_EXCHANGE_SUCCEEDED = "credential.exchange.succeeded"
    CREDENTIAL_EXCHANGE_FAILED = "credential.exchange.failed"
    JOURNEY_STARTED = "journey.started"
    JOURNEY_PHASE_CHANGED = "journey.phase.changed"
    JOURNEY_SUSPENDED = "journey.suspended"
    JOURNEY_RESUMED = "journey.resumed"
    JOURNEY_COMPLETED = "journey.completed"
    JOURNEY_FAILED = "journey.failed"
    RESPONSE_RELEASE_ALLOWED = "response.release.allowed"
    RESPONSE_RELEASE_DENIED = "response.release.denied"


class CanonicalEventDefinition(ImmutableSchema):
    """Telemetry and evidence requirements for one canonical event."""

    name: CanonicalEventName
    severity: EventSeverity = EventSeverity.INFO
    required_fields: frozenset[str] = Field(default_factory=frozenset)
    optional_fields: frozenset[str] = Field(default_factory=frozenset)
    durable_audit_required: bool = False
    active_span_required: bool = True
    capability: str = Field(default="observability", min_length=1, max_length=64)
    enforcement_point: str | None = Field(default=None, min_length=1, max_length=128)

    def event_definition(
        self,
        *,
        attributes: dict[str, TelemetryValue] | None = None,
    ) -> EventDefinition:
        """Return the existing instrumentation event type for emission."""

        return EventDefinition(
            name=self.name.value,
            severity=self.severity,
            attributes=dict(attributes or {}),
        )


_JOURNEY = frozenset({"journey_id"})
_AUTHORITY = _JOURNEY | {"authority_ref", "authority_version"}
_AUTHORIZATION = _JOURNEY | {
    "enforcement_point",
    "decision_effect",
    "decision_ref",
}


def _event(
    name: CanonicalEventName,
    *,
    severity: EventSeverity = EventSeverity.INFO,
    required: frozenset[str] = _JOURNEY,
    durable: bool = False,
    capability: str = "observability",
    enforcement_point: str | None = None,
) -> CanonicalEventDefinition:
    return CanonicalEventDefinition(
        name=name,
        severity=severity,
        required_fields=required,
        durable_audit_required=durable,
        capability=capability,
        enforcement_point=enforcement_point,
    )


CANONICAL_EVENTS: Final = MappingProxyType(
    {
        event.name.value: event
        for event in (
            _event(
                CanonicalEventName.IDENTITY_AUTHENTICATION_SUCCEEDED,
                required=_JOURNEY | {"principal_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_AUTHENTICATION_FAILED,
                severity=EventSeverity.WARNING,
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_PRINCIPAL_NORMALIZED,
                required=_JOURNEY | {"principal_ref"},
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_WORKLOAD_ATTESTED,
                required=_JOURNEY | {"workload_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_ACTOR_BINDING_SUCCEEDED,
                required=_JOURNEY | {"actor_binding_ref", "agent_ref", "workload_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_ACTOR_BINDING_FAILED,
                severity=EventSeverity.ERROR,
                required=_JOURNEY | {"agent_ref", "workload_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_AUTHORITY_ISSUED,
                required=_AUTHORITY,
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_AUTHORITY_REVALIDATED,
                required=_AUTHORITY,
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_AUTHORITY_REVOKED,
                severity=EventSeverity.WARNING,
                required=_AUTHORITY,
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_DELEGATION_CREATED,
                required=_JOURNEY | {"agent_ref", "target_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.IDENTITY_DELEGATION_REJECTED,
                severity=EventSeverity.WARNING,
                required=_JOURNEY | {"agent_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.AUTHORIZATION_EVALUATED,
                required=_AUTHORIZATION,
                durable=True,
                capability="policies",
            ),
            _event(
                CanonicalEventName.AUTHORIZATION_ALLOWED,
                required=_AUTHORIZATION,
                durable=True,
                capability="policies",
            ),
            _event(
                CanonicalEventName.AUTHORIZATION_DENIED,
                severity=EventSeverity.WARNING,
                required=_AUTHORIZATION,
                durable=True,
                capability="policies",
            ),
            _event(
                CanonicalEventName.AUTHORIZATION_AUDIT_PERSISTED,
                required=_JOURNEY | {"decision_ref", "audit_event_ref"},
                capability="identity",
            ),
            _event(
                CanonicalEventName.CREDENTIAL_EXCHANGE_STARTED,
                required=_JOURNEY | {"workload_ref", "target_ref"},
                capability="identity",
            ),
            _event(
                CanonicalEventName.CREDENTIAL_EXCHANGE_SUCCEEDED,
                required=_JOURNEY | {"workload_ref", "target_ref"},
                durable=True,
                capability="identity",
            ),
            _event(
                CanonicalEventName.CREDENTIAL_EXCHANGE_FAILED,
                severity=EventSeverity.ERROR,
                required=_JOURNEY | {"workload_ref", "target_ref"},
                durable=True,
                capability="identity",
            ),
            _event(CanonicalEventName.JOURNEY_STARTED),
            _event(
                CanonicalEventName.JOURNEY_PHASE_CHANGED,
                required=_JOURNEY | {"journey_phase"},
            ),
            _event(
                CanonicalEventName.JOURNEY_SUSPENDED,
                required=_JOURNEY | {"continuation_ref"},
                capability="durable",
            ),
            _event(
                CanonicalEventName.JOURNEY_RESUMED,
                required=_JOURNEY | {"continuation_ref"},
                capability="durable",
            ),
            _event(
                CanonicalEventName.JOURNEY_COMPLETED,
                required=_JOURNEY | {"outcome"},
            ),
            _event(
                CanonicalEventName.JOURNEY_FAILED,
                severity=EventSeverity.ERROR,
                required=_JOURNEY | {"outcome"},
            ),
            _event(
                CanonicalEventName.RESPONSE_RELEASE_ALLOWED,
                required=_AUTHORIZATION | {"release_ref"},
                durable=True,
                capability="identity",
                enforcement_point="response.release",
            ),
            _event(
                CanonicalEventName.RESPONSE_RELEASE_DENIED,
                severity=EventSeverity.WARNING,
                required=_AUTHORIZATION | {"release_ref"},
                durable=True,
                capability="identity",
                enforcement_point="response.release",
            ),
        )
    }
)


def canonical_event_definition(
    name: CanonicalEventName | str,
) -> CanonicalEventDefinition:
    """Resolve one canonical event definition or fail on an unknown event."""

    resolved = CanonicalEventName(name)
    return CANONICAL_EVENTS[resolved.value]
