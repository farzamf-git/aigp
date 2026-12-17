"""Immutable values crossing local or remote execution boundaries."""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts.schema import ImmutableSchema


class RuntimeProtocol(StrEnum):
    """Protocols supported by a hosted agent execution boundary."""

    HTTP = "HTTP"
    MCP = "MCP"
    A2A = "A2A"
    AGUI = "AGUI"


class RuntimeHostKind(StrEnum):
    """Execution substrates that may host a governed agent."""

    AGENTCORE = "agentcore"
    LAMBDA = "lambda"
    HTTP_CONTAINER = "http_container"
    LOCAL = "local"


class RuntimeRef(ImmutableSchema):
    """A provider reference plus an optional endpoint qualifier."""

    identifier: str = Field(min_length=1, max_length=2048)
    qualifier: str | None = Field(default=None, min_length=1, max_length=256)
    account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")

    @model_validator(mode="after")
    def _short_reference_requires_account(self) -> RuntimeRef:
        if not self.identifier.startswith("arn:") and self.account_id is None:
            raise ValueError("account_id is required when identifier is not a full ARN")
        return self


class RuntimeHostTarget(ImmutableSchema):
    """One already-selected execution host.

    Routing chooses the logical target before this value is constructed. The
    host kind selects transport only; it is never a business-routing decision.
    """

    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    kind: RuntimeHostKind
    protocol: RuntimeProtocol = RuntimeProtocol.HTTP
    runtime: RuntimeRef | None = None
    function_arn: str | None = Field(default=None, min_length=1, max_length=2048)
    endpoint_url: str | None = Field(default=None, min_length=1, max_length=2048)
    gateway_target_ref: str | None = Field(default=None, min_length=1, max_length=512)
    capability_refs: tuple[str, ...] = ()
    attributes: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_provider_binding(self) -> RuntimeHostTarget:
        bindings = {
            RuntimeHostKind.AGENTCORE: self.runtime is not None,
            RuntimeHostKind.LAMBDA: self.function_arn is not None,
            RuntimeHostKind.HTTP_CONTAINER: self.endpoint_url is not None,
            RuntimeHostKind.LOCAL: not any((self.runtime, self.function_arn, self.endpoint_url)),
        }
        if not bindings[self.kind]:
            raise ValueError(f"runtime host {self.kind.value} is missing its required binding")
        if self.kind is not RuntimeHostKind.AGENTCORE and self.runtime is not None:
            raise ValueError("only AgentCore hosts may set runtime")
        if self.kind is not RuntimeHostKind.LAMBDA and self.function_arn is not None:
            raise ValueError("only Lambda hosts may set function_arn")
        if self.kind is not RuntimeHostKind.HTTP_CONTAINER and self.endpoint_url is not None:
            raise ValueError("only HTTP-container hosts may set endpoint_url")
        if self.endpoint_url is not None and not self.endpoint_url.startswith("https://"):
            raise ValueError("HTTP-container host endpoints must use HTTPS")
        if self.function_arn is not None and ":lambda:" not in self.function_arn:
            raise ValueError("function_arn must identify an AWS Lambda function")
        if len(self.capability_refs) != len(set(self.capability_refs)):
            raise ValueError("runtime host capability references must be unique")
        return self


class RuntimeSession(ImmutableSchema):
    """Session and user references supplied to a hosted execution."""

    session_id: str = Field(min_length=33, max_length=256)
    user_id: str | None = Field(default=None, min_length=1, max_length=1024)
    mcp_session_id: str | None = Field(default=None, min_length=1, max_length=1024)


class TraceContext(ImmutableSchema):
    """W3C and AWS trace headers propagated across an execution hop."""

    trace_id: str | None = Field(default=None, max_length=128)
    trace_parent: str | None = Field(default=None, max_length=128)
    trace_state: str | None = Field(default=None, max_length=512)
    baggage: str | None = Field(default=None, max_length=8192)

    @field_validator("trace_id", "trace_parent", "trace_state", "baggage")
    @classmethod
    def _empty_is_absent(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    def propagation_headers(self) -> dict[str, str]:
        """Return canonical HTTP propagation headers."""

        values = {
            "x-amzn-trace-id": self.trace_id,
            "traceparent": self.trace_parent,
            "tracestate": self.trace_state,
            "baggage": self.baggage,
        }
        return {key: value for key, value in values.items() if value is not None}


class McpInvocation(ImmutableSchema):
    """Optional MCP metadata carried across an execution boundary."""

    protocol_version: str | None = Field(default=None, min_length=1, max_length=128)
    method: str | None = Field(default=None, min_length=1, max_length=256)
    name: str | None = Field(default=None, min_length=1, max_length=512)


class RuntimeInvocation(ImmutableSchema):
    """One local or remote hosted execution."""

    payload: Any
    runtime: RuntimeRef | None = None
    protocol: RuntimeProtocol = RuntimeProtocol.HTTP
    session: RuntimeSession | None = None
    trace: TraceContext = Field(default_factory=TraceContext)
    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    application_job_id: str | None = Field(default=None, min_length=1, max_length=256)
    mcp: McpInvocation | None = None
    content_type: str = Field(default="application/json", min_length=1, max_length=256)
    accept: str = Field(default="application/json", min_length=1, max_length=256)
    attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_protocol_and_journey(self) -> RuntimeInvocation:
        if self.mcp is not None and self.protocol is not RuntimeProtocol.MCP:
            raise ValueError("MCP invocation metadata requires protocol MCP")
        if (
            self.journey_id is not None
            and self.application_job_id is not None
            and self.journey_id != self.application_job_id
        ):
            raise ValueError("journey_id and application_job_id must identify the same journey")
        if self.journey_id is None and self.application_job_id is not None:
            object.__setattr__(self, "journey_id", self.application_job_id)
        if self.application_job_id is None and self.journey_id is not None:
            object.__setattr__(self, "application_job_id", self.journey_id)
        return self

    def payload_bytes(self) -> bytes:
        """Serialize the payload deterministically."""

        if isinstance(self.payload, bytes):
            return self.payload
        if isinstance(self.payload, bytearray):
            return bytes(self.payload)
        if isinstance(self.payload, str):
            return self.payload.encode("utf-8")
        return json.dumps(
            self.payload,
            separators=(",", ":"),
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")


class RuntimeResponse(ImmutableSchema):
    """Normalized response with any streaming body fully consumed."""

    body: bytes
    content_type: str
    status_code: int = Field(default=200, ge=100, le=599)
    session_id: str | None = None
    mcp_session_id: str | None = None
    mcp_protocol_version: str | None = None
    trace: TraceContext = Field(default_factory=TraceContext)
    request_id: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")

    def json(self) -> Any:
        return json.loads(self.body)


class RuntimeRequestContext(ImmutableSchema):
    """Normalized inbound host request context."""

    session_id: str | None = None
    runtime_user_id: str | None = None
    request_id: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    trace: TraceContext = Field(default_factory=TraceContext)
    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    application_job_id: str | None = Field(default=None, min_length=1, max_length=256)
    journey: Any = None
    identity: Any = None
    identity_evidence: Any = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _canonicalize_journey_id(self) -> RuntimeRequestContext:
        if (
            self.journey_id is not None
            and self.application_job_id is not None
            and self.journey_id != self.application_job_id
        ):
            raise ValueError("journey_id and application_job_id must identify the same journey")
        if self.journey_id is None and self.application_job_id is not None:
            object.__setattr__(self, "journey_id", self.application_job_id)
        if self.application_job_id is None and self.journey_id is not None:
            object.__setattr__(self, "application_job_id", self.journey_id)
        return self
