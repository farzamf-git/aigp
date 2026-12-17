"""Provider-neutral journey context and task-local scope."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

_JOURNEY_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._~:/-]*$"
_PHASE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:/-]*$"


class JourneyContext(ImmutableSchema):
    """Opaque correlation state for one end-to-end application objective.

    A journey may span several traces when execution crosses queues, retries,
    durable checkpoints, or human-review pauses. The context contains
    correlation evidence only and must never be trusted for authorization.
    """

    journey_id: str = Field(
        min_length=1,
        max_length=256,
        pattern=_JOURNEY_ID_PATTERN,
    )
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    application_ref: str | None = Field(default=None, min_length=1, max_length=256)
    phase: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=_PHASE_PATTERN,
    )
    attempt: int = Field(default=1, ge=1, le=1_000_000)
    predecessor_trace_id: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{32}$",
    )
    predecessor_span_id: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{16}$",
    )
    continuation_ref: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def _validate_predecessor(self) -> JourneyContext:
        if (self.predecessor_trace_id is None) is not (self.predecessor_span_id is None):
            raise ValueError("predecessor trace_id and span_id must be supplied together")
        if self.predecessor_trace_id == "0" * 32:
            raise ValueError("predecessor trace_id must not be all zeros")
        if self.predecessor_span_id == "0" * 16:
            raise ValueError("predecessor span_id must not be all zeros")
        return self

    def as_span_attributes(self) -> dict[str, str | int]:
        """Return canonical attributes suitable for spans and span events."""

        values: dict[str, str | int | None] = {
            "agentic.journey.id": self.journey_id,
            "session.id": self.session_id,
            "agentic.application.ref": self.application_ref,
            "agentic.journey.phase": self.phase,
            "agentic.attempt": self.attempt,
            "agentic.previous_trace.id": self.predecessor_trace_id,
            "agentic.previous_span.id": self.predecessor_span_id,
            "agentic.continuation.ref": self.continuation_ref,
        }
        return {key: value for key, value in values.items() if value is not None}

    def as_log_fields(self) -> dict[str, str | int]:
        """Return the same context using flat structured-log field names."""

        values: dict[str, str | int | None] = {
            "journey_id": self.journey_id,
            "session_id": self.session_id,
            "application_ref": self.application_ref,
            "journey_phase": self.phase,
            "attempt": self.attempt,
            "previous_trace_id": self.predecessor_trace_id,
            "previous_span_id": self.predecessor_span_id,
            "continuation_ref": self.continuation_ref,
        }
        return {key: value for key, value in values.items() if value is not None}

    def with_updates(self, **values: Any) -> JourneyContext:
        """Return an updated immutable context without accepting unknown fields."""

        return JourneyContext(**{**self.model_dump(), **values})


_CURRENT_JOURNEY: ContextVar[JourneyContext | None] = ContextVar(
    "agentic_observability_journey",
    default=None,
)


def new_journey_context(
    *,
    session_id: str | None = None,
    application_ref: str | None = None,
    phase: str | None = None,
) -> JourneyContext:
    """Create a server-side opaque journey context using cryptographic entropy."""

    return JourneyContext(
        journey_id=f"jrn_{secrets.token_urlsafe(24)}",
        session_id=session_id,
        application_ref=application_ref,
        phase=phase,
    )


def current_journey() -> JourneyContext | None:
    """Return the journey attached to the current thread or async task."""

    return _CURRENT_JOURNEY.get()


@contextmanager
def journey_scope(journey: JourneyContext) -> Iterator[JourneyContext]:
    """Attach a journey to nested work and restore the previous context."""

    token: Token[JourneyContext | None] = _CURRENT_JOURNEY.set(journey)
    try:
        yield journey
    finally:
        _CURRENT_JOURNEY.reset(token)
