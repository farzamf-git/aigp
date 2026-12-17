"""Immutable configuration and vocabulary for generic agentic telemetry."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from agentic_harness.shared.contracts import ImmutableSchema

TelemetryValue = str | bool | int | float


class ContentKind(StrEnum):
    """Sensitive agent content classes handled by capture policy."""

    PROMPT = "prompt"
    TOOL_ARGUMENTS = "tool_arguments"
    TOOL_RESULT = "tool_result"
    MODEL_INPUT = "model_input"
    MODEL_OUTPUT = "model_output"


class ContentCaptureMode(StrEnum):
    """Available content-capture levels.

    There is deliberately no unrestricted/raw mode. ``REDACTED`` is an explicit
    opt-in and still routes content through the configured redactor.
    """

    NONE = "none"
    METADATA = "metadata"
    REDACTED = "redacted"


class ContentCapturePolicy(ImmutableSchema):
    """Per-content-class capture policy, safe by default."""

    prompt: ContentCaptureMode = ContentCaptureMode.NONE
    tool_arguments: ContentCaptureMode = ContentCaptureMode.NONE
    tool_result: ContentCaptureMode = ContentCaptureMode.NONE
    model_input: ContentCaptureMode = ContentCaptureMode.NONE
    model_output: ContentCaptureMode = ContentCaptureMode.NONE
    max_redacted_length: int = Field(default=512, ge=1, le=4096)

    def mode_for(self, kind: ContentKind) -> ContentCaptureMode:
        """Return the configured capture mode for ``kind``."""

        return ContentCaptureMode(getattr(self, kind.value))


class AttributePolicy(ImmutableSchema):
    """Bounds and deny-list rules applied before telemetry leaves the library."""

    max_attributes: int = Field(default=64, ge=1, le=128)
    max_key_length: int = Field(default=128, ge=1, le=256)
    max_value_length: int = Field(default=512, ge=1, le=4096)
    denied_key_fragments: tuple[str, ...] = (
        "authorization",
        "cookie",
        "password",
        "secret",
        "api_key",
        "access_token",
        "refresh_token",
        "id_token",
        "prompt",
        "tool.arguments",
        "tool_arguments",
        "tool.result",
        "tool_result",
        "model.input",
        "model_input",
        "model.output",
        "model_output",
        "input.value",
        "output.value",
    )
    high_cardinality_key_fragments: tuple[str, ...] = (
        "request_id",
        "session_id",
        "user_id",
        "customer_id",
        "account_id",
        "tenant_id",
        "correlation_id",
        "journey.id",
        "journey_id",
        "continuation.ref",
        "continuation_ref",
        "trace_id",
        "span_id",
        "principal.ref",
        "tenant.ref",
        "application.ref",
        "job.ref",
        "authority.ref",
        "policy_session.ref",
        "workload.ref",
        "runtime.ref",
        "actor_binding.ref",
        "target.ref",
        "decision.ref",
    )

    @field_validator("denied_key_fragments", "high_cardinality_key_fragments")
    @classmethod
    def _normalize_fragments(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(fragment.strip().lower() for fragment in value if fragment.strip())


class CorrelationContext(ImmutableSchema):
    """Bounded identifiers propagated as baggage and attached to spans/logs."""

    correlation_id: str | None = Field(default=None, min_length=1, max_length=256)
    run_id: str | None = Field(default=None, min_length=1, max_length=256)
    session_id: str | None = Field(default=None, min_length=1, max_length=256)
    tenant_id: str | None = Field(default=None, min_length=1, max_length=256)

    def as_attributes(self) -> dict[str, str]:
        """Return standard library correlation attribute names."""

        values = {
            "agentic.correlation.id": self.correlation_id,
            "agentic.run.id": self.run_id,
            "agentic.session.id": self.session_id,
            "agentic.tenant.id": self.tenant_id,
        }
        return {key: value for key, value in values.items() if value is not None}

    def as_baggage(self) -> dict[str, str]:
        """Return baggage names. Hosts decide boundary propagation policy."""

        values = {
            "agentic.correlation_id": self.correlation_id,
            "agentic.run_id": self.run_id,
            "session.id": self.session_id,
            "agentic.tenant_id": self.tenant_id,
        }
        return {key: value for key, value in values.items() if value is not None}


class OperationKind(StrEnum):
    """Coarse operation classes shared by agentic applications."""

    INTERNAL = "internal"
    WORKFLOW = "workflow"
    AGENT = "agent"
    MODEL = "model"
    TOOL = "tool"
    HTTP = "http"
    MESSAGING = "messaging"


class SpanRole(StrEnum):
    """OpenTelemetry span relationship without leaking OTel types into models."""

    INTERNAL = "internal"
    SERVER = "server"
    CLIENT = "client"
    PRODUCER = "producer"
    CONSUMER = "consumer"


class OperationDefinition(ImmutableSchema):
    """Description of one traced operation."""

    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    kind: OperationKind = OperationKind.INTERNAL
    span_role: SpanRole = SpanRole.INTERNAL
    description: str = Field(default="", max_length=512)
    provider_name: str | None = Field(default=None, min_length=1, max_length=128)
    model: str | None = Field(default=None, min_length=1, max_length=256)
    agent_name: str | None = Field(default=None, min_length=1, max_length=128)
    tool_name: str | None = Field(default=None, min_length=1, max_length=128)
    server_address: str | None = Field(default=None, min_length=1, max_length=256)
    server_port: int | None = Field(default=None, ge=1, le=65535)
    attributes: dict[str, TelemetryValue] = Field(default_factory=dict)

    def semantic_attributes(self) -> dict[str, TelemetryValue]:
        """Build safe semantic attributes for the operation."""

        attributes: dict[str, TelemetryValue] = {
            "agentic.operation.name": self.name,
            "agentic.operation.kind": self.kind.value,
        }
        if self.kind in {OperationKind.AGENT, OperationKind.MODEL, OperationKind.TOOL}:
            attributes["gen_ai.operation.name"] = self.name
        if self.provider_name:
            attributes["gen_ai.provider.name"] = self.provider_name
        if self.model:
            attributes["gen_ai.request.model"] = self.model
        if self.agent_name:
            attributes["gen_ai.agent.name"] = self.agent_name
        if self.tool_name:
            attributes["gen_ai.tool.name"] = self.tool_name
        if self.server_address:
            attributes["server.address"] = self.server_address
        if self.server_port is not None:
            attributes["server.port"] = self.server_port
        attributes.update(self.attributes)
        return attributes


class EventSeverity(StrEnum):
    """Portable severity levels for span events and correlated logs."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class EventDefinition(ImmutableSchema):
    """Named event emitted to the active span and Python logging."""

    name: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    severity: EventSeverity = EventSeverity.INFO
    attributes: dict[str, TelemetryValue] = Field(default_factory=dict)


class MetricKind(StrEnum):
    """Metric instrument kind."""

    COUNTER = "counter"
    HISTOGRAM = "histogram"


class MetricDefinition(ImmutableSchema):
    """Bounded metric definition with deny-by-default dimensions."""

    name: str = Field(min_length=1, max_length=255, pattern=r"^[a-zA-Z][a-zA-Z0-9_.-]*$")
    kind: MetricKind
    description: str = Field(default="", max_length=512)
    unit: str = Field(default="", max_length=63)
    allowed_dimensions: frozenset[str] = Field(default_factory=frozenset)
    max_dimensions: int = Field(default=8, ge=0, le=16)

    @field_validator("allowed_dimensions")
    @classmethod
    def _validate_dimensions(cls, value: frozenset[str]) -> frozenset[str]:
        if len(value) > 16:
            raise ValueError("at most 16 allowed dimensions may be declared")
        return frozenset(item.strip() for item in value if item.strip())


class InstrumentationConfig(ImmutableSchema):
    """Configuration for one instrumentation scope."""

    scope_name: str = Field(min_length=1, max_length=255)
    scope_version: str | None = Field(default=None, max_length=64)
    schema_url: str | None = Field(default=None, max_length=512)
    content: ContentCapturePolicy = Field(default_factory=ContentCapturePolicy)
    attributes: AttributePolicy = Field(default_factory=AttributePolicy)
    static_attributes: dict[str, TelemetryValue] = Field(default_factory=dict)
    fail_open: bool = True


class TelemetryRecordKind(StrEnum):
    """Record types exposed to deterministic test/audit hooks."""

    SPAN = "span"
    EVENT = "event"
    COUNTER = "counter"
    HISTOGRAM = "histogram"


class TelemetryRecord(ImmutableSchema):
    """Exporter-independent record delivered to an injected recorder."""

    kind: TelemetryRecordKind
    name: str
    value: int | float | None = None
    status: str | None = None
    attributes: dict[str, TelemetryValue] = Field(default_factory=dict)


def content_size(value: Any) -> int | None:
    """Return a non-content-revealing size where it can be computed safely."""

    if isinstance(value, (str, bytes, bytearray, list, tuple, set, frozenset, dict)):
        return len(value)
    return None
