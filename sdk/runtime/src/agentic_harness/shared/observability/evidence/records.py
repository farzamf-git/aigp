"""Canonical, privacy-safe evidence records and projection helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import (
    EvidenceEnvelope,
    EvidenceValue,
    ImmutableSchema,
    SafeReference,
)
from agentic_harness.shared.observability.context.continuation import SpanContextReference, SpanLink
from agentic_harness.shared.observability.context.identity import (
    IdentityEvidence,
    current_identity_evidence,
    identity_evidence_scope,
)
from agentic_harness.shared.observability.context.journey import (
    JourneyContext,
    current_journey,
    journey_scope,
)
from agentic_harness.shared.observability.evidence.catalog import (
    CanonicalEventDefinition,
    CanonicalEventName,
    canonical_event_definition,
)
from agentic_harness.shared.observability.instrumentation.models import (
    AttributePolicy,
    EventDefinition,
    TelemetryValue,
)

_ATTRIBUTE_POLICY = AttributePolicy()

_RESERVED_EXTRA_FIELDS = frozenset(
    {
        "schema_id",
        "event",
        "occurred_at",
        "journey_id",
        "session_id",
        "application_ref",
        "journey_phase",
        "attempt",
        "previous_trace_id",
        "previous_span_id",
        "continuation_ref",
        "principal_ref",
        "tenant_ref",
        "principal_type",
        "auth_profile",
        "auth_strength",
        "job_ref",
        "authority_ref",
        "authority_version",
        "policy_session_ref",
        "agent_ref",
        "workload_ref",
        "runtime_ref",
        "actor_binding_ref",
        "target_ref",
        "target_type",
        "decision_ref",
        "policy_ref",
        "policy_mode",
        "contract_ref",
        "release_ref",
        "enforcement_point",
        "decision_effect",
        "outcome",
        "action",
        "resource_ref",
        "audit_event_ref",
        "aws_request_id",
        "trace_id",
        "span_id",
    }
)


class CanonicalEvidence(ImmutableSchema):
    """One canonical event plus safe journey, identity, and decision evidence."""

    schema_id: str = "agentic.evidence@v1"
    event: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    journey: JourneyContext
    identity: IdentityEvidence | None = None
    trace_context: SpanContextReference | None = None
    links: tuple[SpanLink, ...] = ()
    enforcement_point: str | None = Field(default=None, min_length=1, max_length=128)
    decision_effect: str | None = Field(default=None, min_length=1, max_length=32)
    outcome: str | None = Field(default=None, min_length=1, max_length=64)
    action: str | None = Field(default=None, min_length=1, max_length=128)
    resource_ref: str | None = Field(default=None, min_length=1, max_length=512)
    audit_event_ref: str | None = Field(default=None, min_length=1, max_length=256)
    aws_request_id: str | None = Field(default=None, min_length=1, max_length=256)
    attributes: dict[str, TelemetryValue] = Field(default_factory=dict)

    @field_validator("occurred_at")
    @classmethod
    def _require_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone")
        return value.astimezone(UTC)

    @field_validator("links")
    @classmethod
    def _bound_links(cls, links: tuple[SpanLink, ...]) -> tuple[SpanLink, ...]:
        if len(links) > 32:
            raise ValueError("an evidence envelope may contain at most 32 links")
        return links

    @field_validator("attributes")
    @classmethod
    def _bound_attributes(
        cls,
        attributes: dict[str, TelemetryValue],
    ) -> dict[str, TelemetryValue]:
        if len(attributes) > 64:
            raise ValueError("an evidence envelope may contain at most 64 extra attributes")
        normalized: dict[str, TelemetryValue] = {}
        for key, value in attributes.items():
            if key in _RESERVED_EXTRA_FIELDS:
                raise ValueError(f"extra evidence attribute {key!r} is reserved")
            if not key or len(key) > 128:
                raise ValueError("evidence attribute keys must contain 1-128 characters")
            lowered = key.lower()
            if any(fragment in lowered for fragment in _ATTRIBUTE_POLICY.denied_key_fragments):
                raise ValueError(f"extra evidence attribute {key!r} is sensitive")
            normalized[key] = value[:512] if isinstance(value, str) else value
        return normalized

    @model_validator(mode="after")
    def _require_consistent_application_reference(self) -> CanonicalEvidence:
        identity_application = self.identity.application_ref if self.identity is not None else None
        if (
            self.journey.application_ref is not None
            and identity_application is not None
            and self.journey.application_ref != identity_application
        ):
            raise ValueError("journey and identity application_ref values must match")
        return self

    def as_span_attributes(self) -> dict[str, TelemetryValue]:
        """Project the envelope into canonical span/span-event attributes."""

        values: dict[str, TelemetryValue | None] = {
            **self.attributes,
            "agentic.evidence.schema": self.schema_id,
            "agentic.event.name": self.event,
            **self.journey.as_span_attributes(),
            **(self.identity.as_span_attributes() if self.identity is not None else {}),
            "agentic.authorization.pep": self.enforcement_point,
            "agentic.authorization.effect": self.decision_effect,
            "agentic.outcome": self.outcome,
            "agentic.action": self.action,
            "agentic.resource.ref": self.resource_ref,
            "agentic.audit.event.ref": self.audit_event_ref,
            "aws.request_id": self.aws_request_id,
        }
        return {key: value for key, value in values.items() if value is not None}

    def as_log_fields(self) -> dict[str, TelemetryValue]:
        """Project the envelope into a flat, query-oriented JSON record."""

        values: dict[str, TelemetryValue | None] = {
            **self.attributes,
            "schema_id": self.schema_id,
            "event": self.event,
            "occurred_at": self.occurred_at.isoformat().replace("+00:00", "Z"),
            **self.journey.as_log_fields(),
            **(self.identity.as_log_fields() if self.identity is not None else {}),
            "enforcement_point": self.enforcement_point,
            "decision_effect": self.decision_effect,
            "outcome": self.outcome,
            "action": self.action,
            "resource_ref": self.resource_ref,
            "audit_event_ref": self.audit_event_ref,
            "aws_request_id": self.aws_request_id,
            "trace_id": (self.trace_context.trace_id if self.trace_context is not None else None),
            "span_id": (self.trace_context.span_id if self.trace_context is not None else None),
        }
        return {key: value for key, value in values.items() if value is not None}

    def present_fields(self) -> frozenset[str]:
        """Return non-null flat fields for requirement/completeness checks."""

        return frozenset(self.as_log_fields())

    def definition(self) -> CanonicalEventDefinition | None:
        """Return the canonical definition, or ``None`` for a module event."""

        try:
            return canonical_event_definition(self.event)
        except ValueError:
            return None

    def missing_required_fields(self) -> frozenset[str]:
        """Return fields missing from this canonical event instance."""

        definition = self.definition()
        if definition is None:
            return frozenset()
        return definition.required_fields - self.present_fields()

    def validate_required_fields(self) -> CanonicalEvidence:
        """Raise when a canonical event omits required evidence."""

        missing = self.missing_required_fields()
        if missing:
            raise ValueError(
                f"event {self.event!r} is missing required evidence: {', '.join(sorted(missing))}"
            )
        return self

    def event_definition(self) -> EventDefinition:
        """Return the existing instrumentation event model for this evidence."""

        definition = self.definition()
        if definition is None:
            return EventDefinition(name=self.event, attributes=self.as_span_attributes())
        return definition.event_definition(attributes=self.as_span_attributes())

    def to_evidence_envelope(
        self,
        *,
        event_id: str,
        producer: str,
        references: tuple[SafeReference, ...] = (),
    ) -> EvidenceEnvelope:
        """Adapt canonical telemetry evidence to the shared generic contract."""

        log_fields = self.as_log_fields()
        attributes: dict[str, EvidenceValue] = {
            key: value for key, value in log_fields.items() if key not in {"event", "occurred_at"}
        }
        return EvidenceEnvelope.from_mapping(
            event_id=event_id,
            event_type=self.event,
            producer=producer,
            attributes=attributes,
            references=references,
            occurred_at=self.occurred_at,
        )


def evidence_attributes(
    *,
    journey: JourneyContext | None = None,
    identity: IdentityEvidence | None = None,
    attributes: dict[str, TelemetryValue] | None = None,
) -> dict[str, TelemetryValue]:
    """Combine current safe scopes into canonical span attributes."""

    resolved_journey = journey or current_journey()
    resolved_identity = identity or current_identity_evidence()
    values: dict[str, TelemetryValue] = dict(attributes or {})
    if resolved_journey is not None:
        values.update(resolved_journey.as_span_attributes())
    if resolved_identity is not None:
        values.update(resolved_identity.as_span_attributes())
    return values


@contextmanager
def evidence_scope(evidence: CanonicalEvidence) -> Iterator[CanonicalEvidence]:
    """Bind an envelope's safe contexts while existing instrumentation emits it."""

    with journey_scope(evidence.journey):
        with identity_evidence_scope(evidence.identity):
            yield evidence


def canonical_evidence(
    event: CanonicalEventName | str,
    *,
    journey: JourneyContext | None = None,
    identity: IdentityEvidence | None = None,
    validate: bool = True,
    **values: Any,
) -> CanonicalEvidence:
    """Build canonical evidence from explicit or task-local safe contexts."""

    definition = canonical_event_definition(event)
    resolved_journey = journey or current_journey()
    if resolved_journey is None:
        raise ValueError("canonical evidence requires an active or explicit JourneyContext")
    if definition.enforcement_point is not None:
        values.setdefault("enforcement_point", definition.enforcement_point)
    envelope = CanonicalEvidence(
        event=definition.name.value,
        journey=resolved_journey,
        identity=identity or current_identity_evidence(),
        **values,
    )
    return envelope.validate_required_fields() if validate else envelope
