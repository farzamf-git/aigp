"""Provider-neutral model-inference contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.shared.contracts.schema import ImmutableSchema


class InferenceApi(StrEnum):
    """Supported model API families."""

    CONVERSE = "converse"
    CONVERSE_STREAM = "converse_stream"
    INVOKE_MODEL = "invoke_model"
    INVOKE_MODEL_STREAM = "invoke_model_stream"
    RESPONSES = "responses"
    CHAT_COMPLETIONS = "chat_completions"
    MESSAGES = "messages"


class InferenceEndpoint(StrEnum):
    """Physical model-inference endpoint family."""

    BEDROCK_RUNTIME = "bedrock_runtime"
    BEDROCK_MANTLE = "bedrock_mantle"
    AGENTCORE_GATEWAY = "agentcore_gateway"


class InferenceUsage(ImmutableSchema):
    """Provider-normalized token accounting."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cache_read_input_tokens: int = Field(default=0, ge=0)
    cache_write_input_tokens: int = Field(default=0, ge=0)


class InferenceTarget(ImmutableSchema):
    """One already-selected endpoint/API/model destination."""

    target_ref: str = Field(min_length=1, max_length=512)
    endpoint: InferenceEndpoint
    api: InferenceApi
    model_id: str = Field(min_length=1, max_length=512)
    region: str = Field(min_length=1, max_length=64)
    contract_ref: str | None = Field(default=None, min_length=1, max_length=512)
    gateway_target_ref: str | None = Field(default=None, min_length=1, max_length=512)

    @model_validator(mode="after")
    def validate_endpoint_api(self) -> InferenceTarget:
        if self.endpoint is InferenceEndpoint.AGENTCORE_GATEWAY and not self.gateway_target_ref:
            raise ValueError("AgentCore Gateway inference targets require gateway_target_ref")
        if self.endpoint is not InferenceEndpoint.AGENTCORE_GATEWAY and self.gateway_target_ref:
            raise ValueError("gateway_target_ref is valid only for AgentCore Gateway targets")
        return self


class InferenceInvocation(ImmutableSchema):
    """Typed envelope for invoking exactly one selected target."""

    target: InferenceTarget
    payload: dict[str, Any]
    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    prompt_ref: str | None = Field(default=None, min_length=1, max_length=512)
    authority_ref: str | None = Field(default=None, min_length=1, max_length=512)
    principal_ref: str | None = Field(default=None, min_length=1, max_length=512)
    agent_ref: str | None = Field(default=None, min_length=1, max_length=512)
    workload_ref: str | None = Field(default=None, min_length=1, max_length=512)


class InferenceResponse(ImmutableSchema):
    """Provider-normalized response with the original bounded object."""

    target: InferenceTarget
    output: dict[str, Any]
    usage: InferenceUsage = Field(default_factory=InferenceUsage)
    stop_reason: str | None = Field(default=None, max_length=128)
    request_id: str | None = Field(default=None, max_length=256)


class InferenceStreamEvent(ImmutableSchema):
    """Normalized streaming event without provider credentials or transport state."""

    event_type: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)
    usage: InferenceUsage | None = None


class InferenceCapabilities(ImmutableSchema):
    """Capabilities for one model pattern on one physical endpoint."""

    model_pattern: str = Field(min_length=1, max_length=512)
    endpoint: InferenceEndpoint
    apis: frozenset[InferenceApi] = Field(min_length=1)
    unsupported_parameters: frozenset[str] = Field(default_factory=frozenset)
    prompt_cache: bool = False
    structured_output: bool = False
    streaming: bool = False


__all__ = [
    "InferenceApi",
    "InferenceCapabilities",
    "InferenceEndpoint",
    "InferenceInvocation",
    "InferenceResponse",
    "InferenceStreamEvent",
    "InferenceTarget",
    "InferenceUsage",
]
