"""Native AgentCore inference-connector target definition."""

import re
from typing import Literal

from pydantic import Field, field_validator

from agentic_harness.control_plane.gateway.targets.common import DefaultContractTargetDefinition
from agentic_harness.control_plane.gateway.targets.types import TargetProtocol
from agentic_harness.shared.contracts import ContractKind

_AGENTCORE_RESERVED_INFERENCE_TARGET_NAMES = frozenset({"llm"})
_RESTRICTED_PROPAGATION_HEADERS = frozenset(
    {
        "accept",
        "accept-ch",
        "accept-ch-lifetime",
        "accept-charset",
        "accept-encoding",
        "accept-language",
        "accept-ranges",
        "access-control-allow-credentials",
        "access-control-allow-headers",
        "access-control-allow-methods",
        "access-control-allow-origin",
        "access-control-expose-headers",
        "access-control-max-age",
        "access-control-request-headers",
        "access-control-request-method",
        "authorization",
        "cache-control",
        "cf-connecting-ip",
        "cf-ray",
        "clear-site-data",
        "connection",
        "content-encoding",
        "content-language",
        "content-length",
        "content-location",
        "content-range",
        "content-security-policy",
        "content-security-policy-report-only",
        "content-type",
        "cookie",
        "cross-origin-embedder-policy",
        "cross-origin-opener-policy",
        "cross-origin-resource-policy",
        "date",
        "downlink",
        "dpr",
        "ect",
        "etag",
        "expect-ct",
        "expires",
        "feature-policy",
        "from",
        "host",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "keep-alive",
        "last-modified",
        "link",
        "location",
        "origin",
        "permissions-policy",
        "pragma",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "public-key-pins",
        "public-key-pins-report-only",
        "range",
        "referer",
        "referrer-policy",
        "retry-after",
        "rtt",
        "save-data",
        "sec-websocket-accept",
        "sec-websocket-extensions",
        "sec-websocket-key",
        "sec-websocket-protocol",
        "sec-websocket-version",
        "server",
        "set-cookie",
        "strict-transport-security",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "user-agent",
        "vary",
        "via",
        "viewport-width",
        "width",
        "x-cache",
        "x-content-type-options",
        "x-csrf-token",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-frame-options",
        "x-real-ip",
        "x-requested-with",
        "x-served-by",
        "x-xss-protection",
        "www-authenticate",
    }
)
_AGENTCORE_CUSTOM_HEADER_PREFIX = "x-amzn-bedrock-agentcore-runtime-custom-"


class InferenceTargetDefinition(DefaultContractTargetDefinition):
    """Native AgentCore inference connector target."""

    contract_kind = ContractKind.AGENT_TO_MODEL
    contract_target = "model"

    protocol: Literal[TargetProtocol.INFERENCE] = TargetProtocol.INFERENCE
    model_id: str
    connector_id: str = "bedrock-mantle"
    allowed_request_headers: tuple[str, ...] = Field(default=(), max_length=10)

    @field_validator("name", check_fields=False)
    @classmethod
    def validate_agentcore_target_name(cls, name: str) -> str:
        if name.lower() in _AGENTCORE_RESERVED_INFERENCE_TARGET_NAMES:
            raise ValueError(f"AgentCore reserves inference target name {name!r}")
        return name

    @field_validator("allowed_request_headers")
    @classmethod
    def validate_allowed_request_headers(cls, headers: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(header.strip() for header in headers)
        if len({header.lower() for header in normalized}) != len(normalized):
            raise ValueError("allowed request headers must be unique")
        for header in normalized:
            if len(header) > 100:
                raise ValueError("allowed request header names must not exceed 100 characters")
            if not re.fullmatch(r"[A-Za-z0-9_-]+", header):
                raise ValueError(f"invalid HTTP request header name: {header!r}")
            lowered = header.lower()
            if lowered in _RESTRICTED_PROPAGATION_HEADERS:
                raise ValueError(f"restricted request header cannot be propagated: {header}")
            if lowered.startswith("x-amz-"):
                raise ValueError("X-Amz-* request headers are reserved by AgentCore Gateway")
            if lowered.startswith("x-amzn-") and not lowered.startswith(
                _AGENTCORE_CUSTOM_HEADER_PREFIX
            ):
                raise ValueError("X-Amzn-* request headers are reserved by AgentCore Gateway")
        return normalized


__all__ = ["InferenceTargetDefinition"]
