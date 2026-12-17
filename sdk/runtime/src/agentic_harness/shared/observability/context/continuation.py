"""Provider-neutral trace-link and durable-continuation representations."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.observability.context.journey import JourneyContext
from agentic_harness.shared.observability.instrumentation.models import (
    AttributePolicy,
    TelemetryValue,
)

_ATTRIBUTE_POLICY = AttributePolicy()


class SpanContextReference(ImmutableSchema):
    """Portable reference to a completed or remote span.

    This is deliberately plain data. A host adapter may translate it into an
    OpenTelemetry ``SpanContext``/``Link`` without requiring this model to know
    about an SDK, provider, sampler, or exporter.
    """

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    trace_flags: int = Field(default=0, ge=0, le=255)
    trace_state: str | None = Field(default=None, max_length=512)
    remote: bool = True

    @model_validator(mode="after")
    def _reject_invalid_zero_ids(self) -> SpanContextReference:
        if self.trace_id == "0" * 32:
            raise ValueError("trace_id must not be all zeros")
        if self.span_id == "0" * 16:
            raise ValueError("span_id must not be all zeros")
        return self

    def as_log_fields(self) -> dict[str, str | int | bool]:
        """Return fields suitable for structured continuation evidence."""

        values: dict[str, str | int | bool | None] = {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "trace_flags": self.trace_flags,
            "trace_state": self.trace_state,
            "trace_remote": self.remote,
        }
        return {key: value for key, value in values.items() if value is not None}


class SpanLinkRelationship(StrEnum):
    """Why a new span is related to a prior span without being its child."""

    CONTINUATION = "continuation"
    DELEGATION = "delegation"
    RETRY = "retry"
    RELATED = "related"


class SpanLink(ImmutableSchema):
    """Portable span-link request consumed by a host instrumentation adapter."""

    context: SpanContextReference
    relationship: SpanLinkRelationship = SpanLinkRelationship.RELATED
    attributes: dict[str, TelemetryValue] = Field(default_factory=dict)

    @field_validator("attributes")
    @classmethod
    def _bound_attributes(
        cls,
        attributes: dict[str, TelemetryValue],
    ) -> dict[str, TelemetryValue]:
        if len(attributes) > 16:
            raise ValueError("a span link may contain at most 16 attributes")
        normalized: dict[str, TelemetryValue] = {}
        for key, value in attributes.items():
            if not key or len(key) > 128:
                raise ValueError("span-link attribute keys must contain 1-128 characters")
            lowered = key.lower()
            if any(fragment in lowered for fragment in _ATTRIBUTE_POLICY.denied_key_fragments):
                raise ValueError(f"span-link attribute {key!r} is sensitive")
            normalized[key] = value[:512] if isinstance(value, str) else value
        return normalized

    def as_attributes(self) -> dict[str, TelemetryValue]:
        """Return bounded link metadata; trace/span IDs stay in ``context``."""

        return {
            "agentic.link.relationship": self.relationship.value,
            **self.attributes,
        }


class JourneyContinuation(ImmutableSchema):
    """Opaque durable correlation state for resuming a journey safely.

    Identity credentials and authorization state are intentionally absent.
    Resumed work must independently rehydrate and revalidate authority.
    """

    schema_id: str = "agentic.journey.continuation@v1"
    journey_id: str = Field(
        min_length=1,
        max_length=256,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._~:/-]*$",
    )
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    application_ref: str | None = Field(default=None, min_length=1, max_length=256)
    phase: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$",
    )
    attempt: int = Field(default=1, ge=1, le=1_000_000)
    continuation_ref: str = Field(min_length=1, max_length=256)
    predecessor: SpanContextReference | None = None

    @classmethod
    def from_journey(
        cls,
        journey: JourneyContext,
        *,
        continuation_ref: str,
        predecessor: SpanContextReference | None = None,
    ) -> JourneyContinuation:
        """Capture only portable correlation state at a durable boundary."""

        return cls(
            journey_id=journey.journey_id,
            session_id=journey.session_id,
            application_ref=journey.application_ref,
            phase=journey.phase,
            attempt=journey.attempt,
            continuation_ref=continuation_ref,
            predecessor=predecessor,
        )

    def resume(self, *, phase: str | None = None) -> JourneyContext:
        """Create the next-attempt journey context for resumed execution."""

        return JourneyContext(
            journey_id=self.journey_id,
            session_id=self.session_id,
            application_ref=self.application_ref,
            phase=phase or self.phase,
            attempt=self.attempt + 1,
            predecessor_trace_id=(
                self.predecessor.trace_id if self.predecessor is not None else None
            ),
            predecessor_span_id=(
                self.predecessor.span_id if self.predecessor is not None else None
            ),
            continuation_ref=self.continuation_ref,
        )

    def span_link(self) -> SpanLink | None:
        """Return a continuation link when predecessor trace evidence exists."""

        if self.predecessor is None:
            return None
        return SpanLink(
            context=self.predecessor,
            relationship=SpanLinkRelationship.CONTINUATION,
            attributes={"agentic.journey.id": self.journey_id},
        )
