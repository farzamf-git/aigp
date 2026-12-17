"""Base schema primitives every platform and application model inherits.

These types set the shared conventions (immutability, strictness, serialization)
so downstream models declare *fields*, not boilerplate:

- :class:`BaseSchema` — mutable base with strict config, for records that evolve.
- :class:`ImmutableSchema` — frozen, ``extra="forbid"`` base for value objects
  (identity contexts, authority records, audit events, contract envelopes).
- :class:`ExtractedValue` — a generic value + confidence wrapper.
- :class:`ConfidenceLevel` / :class:`ApprovalStatus` — reusable enums.
- :class:`MockConfig` — simulated-service behavior config.

Domain schemas (consumer ``ApplicationData``, identity ``PrincipalIdentity``,
etc.) subclass these instead of re-declaring the same Pydantic config.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class BaseSchema(BaseModel):
    """Mutable base for evolving records.

    Uses ``str_strip_whitespace`` and validation on assignment so records stay
    well-formed as they are mutated through a pipeline. Domain records that are
    updated in place (application records, ledgers) subclass this.
    """

    model_config = ConfigDict(
        str_strip_whitespace=True,
        validate_assignment=True,
    )


class ImmutableSchema(BaseModel):
    """Frozen, strict base for value objects.

    ``frozen=True`` makes instances hashable and safe to share across threads and
    async tasks; ``extra="forbid"`` rejects unknown fields so a typo or an
    out-of-contract key fails loudly. Identity, authority, audit, and contract
    envelope types subclass this.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)


class ConfidenceLevel(StrEnum):
    """Generic confidence classification for extracted or inferred values."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    LOW_CONFIDENCE = "low_confidence"


class ApprovalStatus(StrEnum):
    """Lifecycle status for a curated/approved artifact (memory, precedent)."""

    PENDING = "pending"
    CONFIRMED = "confirmed"
    SUPERSEDED = "superseded"
    INVALIDATED = "invalidated"
    FAILED = "failed"


class ExtractedValue[T](ImmutableSchema):
    """A value plus how confident its producer is about it.

    Generic over the value type so a caller can carry a typed value with a
    numeric confidence and a coarse :class:`ConfidenceLevel`. Domain extractors
    (e.g. the consumer ``ExtractedField``) can subclass or wrap this.
    """

    value: T | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence_level: ConfidenceLevel = ConfidenceLevel.LOW


class MockConfig(BaseSchema):
    """Configuration controlling how a mock/simulated service behaves.

    Fields:
        delay_ms: Simulated network latency in milliseconds before returning.
        error_rate: Probability in ``[0.0, 1.0]`` that a call returns a simulated
            failure instead of data.
        error_message: Message attached to a simulated failure.
    """

    delay_ms: int = Field(default=500, ge=0)
    error_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    error_message: str = "Service unavailable"
