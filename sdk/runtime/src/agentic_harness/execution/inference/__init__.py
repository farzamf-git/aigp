"""Invoke one already-selected model endpoint/API/model target.

Inference owns provider capabilities, request normalization, provider adapters,
single-target dispatch, usage normalization, and invocation telemetry. It does
not select targets, retry across targets, authorize callers, or implement
Gateway transport. Those concerns remain in routing, identity/policies, and
gateway integrations respectively.
"""

from agentic_harness.execution.inference.capabilities import (
    model_capabilities,
    normalize_request,
    require_explicit_output_limit,
    require_supported_api,
)
from agentic_harness.execution.inference.clients import (
    bedrock_agentcore_client,
    bedrock_agentcore_control_client,
    bedrock_runtime_client,
    get_boto_config,
    get_client,
    get_resource,
)
from agentic_harness.execution.inference.config import BaseInferenceConfig
from agentic_harness.execution.inference.converse import (
    GatewayInferenceError,
    GuardrailIntervention,
    LlmGuardrail,
    cache_token_usage_of,
    cache_usage_of,
    converse_direct,
    route_converse,
    token_usage_of,
)
from agentic_harness.execution.inference.evidence import InferenceEvidence, safe_evidence_fields
from agentic_harness.execution.inference.integrations.gateway import GatewayInferenceInvoker
from agentic_harness.execution.inference.invocation import (
    InferenceConfigurationError,
    InferenceDispatcher,
    InferenceError,
    InferenceProtocolError,
    InferenceTransportError,
    invoke_selected_converse,
    usage_of,
)
from agentic_harness.execution.inference.observability import (
    default_on_event,
    default_on_token_metric,
    default_span,
)
from agentic_harness.execution.inference.providers import (
    BedrockCompatibleInvoker,
    BedrockConverseInvoker,
    BedrockConverseStreamInvoker,
    BedrockInvokeModelInvoker,
    BedrockInvokeModelStreamInvoker,
    BedrockMantleInvoker,
)
from agentic_harness.shared.contracts import (
    InferenceApi,
    InferenceCapabilities,
    InferenceEndpoint,
    InferenceInvocation,
    InferenceResponse,
    InferenceStreamEvent,
    InferenceTarget,
    InferenceUsage,
)

__all__ = [
    # clients
    "get_client",
    "get_resource",
    "get_boto_config",
    "bedrock_runtime_client",
    "bedrock_agentcore_client",
    "bedrock_agentcore_control_client",
    # provider-neutral contracts and configuration
    "BaseInferenceConfig",
    "InferenceApi",
    "InferenceCapabilities",
    "InferenceEndpoint",
    "InferenceInvocation",
    "InferenceResponse",
    "InferenceStreamEvent",
    "InferenceTarget",
    "InferenceUsage",
    # capabilities and exact-target invocation
    "model_capabilities",
    "normalize_request",
    "require_explicit_output_limit",
    "require_supported_api",
    "InferenceDispatcher",
    "InferenceConfigurationError",
    "InferenceError",
    "InferenceProtocolError",
    "InferenceTransportError",
    "invoke_selected_converse",
    "usage_of",
    # endpoint adapters
    "BedrockCompatibleInvoker",
    "BedrockConverseInvoker",
    "BedrockConverseStreamInvoker",
    "BedrockInvokeModelInvoker",
    "BedrockInvokeModelStreamInvoker",
    "BedrockMantleInvoker",
    "GatewayInferenceInvoker",
    # converse engine
    "route_converse",
    "converse_direct",
    "token_usage_of",
    "cache_usage_of",
    "cache_token_usage_of",
    "LlmGuardrail",
    "GatewayInferenceError",
    "GuardrailIntervention",
    "InferenceEvidence",
    "safe_evidence_fields",
    # default observability seams (agentic_harness.shared.observability-backed)
    "default_span",
    "default_on_event",
    "default_on_token_metric",
]
