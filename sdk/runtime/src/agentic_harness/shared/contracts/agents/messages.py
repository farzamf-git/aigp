"""Framework-neutral contracts for typed agent-to-agent handoffs.

The contracts in this module describe the control envelope around a domain
payload.  They deliberately do not define consumer data, transport behavior,
credentials, or framework-specific agent objects.

Identity is represented only by :class:`~agentic_harness.shared.contracts.SafeReference`
values.  Context metadata contains counts, sizes, schema references, and opaque
references rather than context content, so it is safe to attach to operational
evidence.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, TypeAdapter, field_validator, model_validator

from agentic_harness.shared.contracts.evidence.models import SafeReference
from agentic_harness.shared.contracts.evidence.versioning import SchemaVersion
from agentic_harness.shared.contracts.schema import ImmutableSchema

_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,255}$"
_COMPONENT_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,127}$"
_CONTRACT_REF_PATTERN = r"^[^\s@]{1,192}@[^\s@]{1,63}$"
_CODE_PATTERN = r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$"
_SCHEMA_REF_PATTERN = r"^[^\s]{1,256}$"

MAX_HANDOFF_IDENTITY_REFERENCES = 16
MAX_CONTEXT_SERIALIZED_BYTES = 4 * 1024 * 1024
MAX_CONTEXT_ESTIMATED_TOKENS = 1_048_576
MAX_CONTEXT_FIELD_COUNT = 65_536
MAX_INPUT_REQUIREMENTS = 32

HANDOFF_SCHEMA_VERSION = SchemaVersion(name="agentic.handoff", major=1, minor=0)


class _StrictImmutableSchema(ImmutableSchema):
    """Strict immutable base used only by the new handoff wire models."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class AgentContextMetadata(_StrictImmutableSchema):
    """Content-free metadata describing context supplied to an invocation.

    ``context_ref`` may point to an access-controlled context object, but the
    context itself must not be copied into this metadata.  The upper bounds are
    protocol safety limits, not application budgets; a consuming application
    should normally configure smaller limits through ``ContextContract``.
    """

    schema_ref: str | None = Field(default=None, pattern=_SCHEMA_REF_PATTERN)
    context_ref: SafeReference | None = None
    serialized_bytes: int = Field(default=0, ge=0, le=MAX_CONTEXT_SERIALIZED_BYTES)
    estimated_tokens: int = Field(default=0, ge=0, le=MAX_CONTEXT_ESTIMATED_TOKENS)
    field_count: int = Field(default=0, ge=0, le=MAX_CONTEXT_FIELD_COUNT)
    redacted_field_count: int = Field(default=0, ge=0, le=MAX_CONTEXT_FIELD_COUNT)
    omitted_field_count: int = Field(default=0, ge=0, le=MAX_CONTEXT_FIELD_COUNT)
    truncated: bool = False

    @model_validator(mode="after")
    def _validate_counts(self) -> AgentContextMetadata:
        if self.redacted_field_count > self.field_count:
            raise ValueError("redacted_field_count cannot exceed field_count")
        return self


class AgentInvocation(_StrictImmutableSchema):
    """One typed invocation crossing an agent-to-agent boundary.

    ``payload`` remains domain-owned and must be validated against
    ``contract_ref`` by the sender and receiver.  Identity fields accept only
    opaque ``SafeReference`` values; raw principals, tokens, credentials, and
    authorization documents do not belong in this envelope.
    """

    schema_version: SchemaVersion = HANDOFF_SCHEMA_VERSION
    invocation_id: str = Field(pattern=_ID_PATTERN)
    contract_ref: str = Field(pattern=_CONTRACT_REF_PATTERN)
    correlation_id: str = Field(pattern=_ID_PATTERN)
    causation_id: str | None = Field(default=None, pattern=_ID_PATTERN)
    source: str = Field(pattern=_COMPONENT_PATTERN)
    target: str = Field(pattern=_COMPONENT_PATTERN)
    identity_references: tuple[SafeReference, ...] = Field(
        default=(),
        max_length=MAX_HANDOFF_IDENTITY_REFERENCES,
    )
    context: AgentContextMetadata = Field(default_factory=AgentContextMetadata)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("identity_references", mode="before")
    @classmethod
    def _accept_json_identity_array(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def _validate_references(self) -> AgentInvocation:
        if len(self.identity_references) != len(set(self.identity_references)):
            raise ValueError("identity_references must not contain exact duplicates")
        return self


class AgentInputRequirement(_StrictImmutableSchema):
    """A content-free description of one input needed to resume an invocation."""

    name: str = Field(pattern=_COMPONENT_PATTERN)
    reason_code: str = Field(pattern=_CODE_PATTERN)
    schema_ref: str | None = Field(default=None, pattern=_SCHEMA_REF_PATTERN)


class _AgentOutcomeBase(_StrictImmutableSchema):
    """Correlation metadata shared by every terminal or deferred outcome."""

    schema_version: SchemaVersion = HANDOFF_SCHEMA_VERSION
    outcome: str
    invocation_id: str = Field(pattern=_ID_PATTERN)
    contract_ref: str = Field(pattern=_CONTRACT_REF_PATTERN)
    correlation_id: str = Field(pattern=_ID_PATTERN)
    identity_references: tuple[SafeReference, ...] = Field(
        default=(),
        max_length=MAX_HANDOFF_IDENTITY_REFERENCES,
    )

    @field_validator("identity_references", mode="before")
    @classmethod
    def _accept_json_identity_array(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def _validate_references(self) -> _AgentOutcomeBase:
        if len(self.identity_references) != len(set(self.identity_references)):
            raise ValueError("identity_references must not contain exact duplicates")
        return self


class AgentSuccess(_AgentOutcomeBase):
    """The invocation completed successfully with a contract-owned result."""

    outcome: Literal["success"] = "success"
    result: dict[str, Any] = Field(default_factory=dict)


class AgentError(_AgentOutcomeBase):
    """The invocation failed without exposing an exception or sensitive data."""

    outcome: Literal["error"] = "error"
    code: str = Field(pattern=_CODE_PATTERN)
    message: str = Field(min_length=1, max_length=1024)
    retryable: bool = False
    retry_after_seconds: int | None = Field(default=None, ge=0, le=86_400)

    @model_validator(mode="after")
    def _validate_retry(self) -> AgentError:
        if self.retry_after_seconds is not None and not self.retryable:
            raise ValueError("retry_after_seconds requires retryable=True")
        return self


class AgentNeedsInput(_AgentOutcomeBase):
    """The invocation paused because explicitly described input is required."""

    outcome: Literal["needs_input"] = "needs_input"
    requirements: tuple[AgentInputRequirement, ...] = Field(
        min_length=1,
        max_length=MAX_INPUT_REQUIREMENTS,
    )
    resume_contract_ref: str | None = Field(
        default=None,
        pattern=_CONTRACT_REF_PATTERN,
    )

    @field_validator("requirements", mode="before")
    @classmethod
    def _accept_json_requirements_array(cls, value: object) -> object:
        return tuple(value) if isinstance(value, list) else value

    @model_validator(mode="after")
    def _validate_requirements(self) -> AgentNeedsInput:
        names = tuple(requirement.name for requirement in self.requirements)
        if len(names) != len(set(names)):
            raise ValueError("input requirement names must be unique")
        return self


class AgentAcceptedAsync(_AgentOutcomeBase):
    """The invocation was accepted and will complete outside this request."""

    outcome: Literal["accepted_async"] = "accepted_async"
    operation_ref: SafeReference
    status_contract_ref: str = Field(pattern=_CONTRACT_REF_PATTERN)
    poll_after_seconds: int | None = Field(default=None, ge=0, le=86_400)


type AgentOutcome = Annotated[
    AgentSuccess | AgentError | AgentNeedsInput | AgentAcceptedAsync,
    Field(discriminator="outcome"),
]

AGENT_OUTCOME_ADAPTER = TypeAdapter(AgentOutcome)


def validate_agent_outcome(value: object) -> AgentOutcome:
    """Strictly validate and discriminate an arbitrary outcome value."""

    return AGENT_OUTCOME_ADAPTER.validate_python(value, strict=True)


__all__ = [
    "AGENT_OUTCOME_ADAPTER",
    "HANDOFF_SCHEMA_VERSION",
    "MAX_CONTEXT_ESTIMATED_TOKENS",
    "MAX_CONTEXT_FIELD_COUNT",
    "MAX_CONTEXT_SERIALIZED_BYTES",
    "MAX_HANDOFF_IDENTITY_REFERENCES",
    "MAX_INPUT_REQUIREMENTS",
    "AgentAcceptedAsync",
    "AgentContextMetadata",
    "AgentError",
    "AgentInputRequirement",
    "AgentInvocation",
    "AgentNeedsInput",
    "AgentOutcome",
    "AgentSuccess",
    "validate_agent_outcome",
]
