"""Provider routing, failover, and resilience for agentic LLM traffic.

Sits between a caller and the model providers, deciding *where* a request goes
and keeping it flowing when a provider degrades — composing AWS-native resilience
(cross-Region inference profiles, boto3 adaptive retry, CloudWatch) rather than
reinventing it, and adding the cross-provider policy layer AWS doesn't provide.

The routing planes are owned here (deliberately NOT Bedrock's native prompt
router):

- **Deterministic** (:class:`DeterministicRouter`): a first-match rule table over
  a request's structured attributes. Fast, predictable, offline. Its
  ``route_explained`` returns the operational selection separately from bounded
  content-free decision evidence; predicate failures fail closed.
- **Semantic** (:class:`SemanticRouter`): route by meaning via nearest-exemplar
  similarity over embeddings (host wires Bedrock Titan embeddings through an
  injected ``embed``). Tunable exemplars + threshold.
  :class:`PersistentSemanticRouter` is the governed variant backed by an injected
  vector store and a versioned :class:`ExemplarSet`, with off/shadow/serve modes.
- **Complexity** (:class:`ComplexityRouter`): route by difficulty. The primary
  :class:`ContentWeightedComplexityCalculator` blends an injected content
  analyzer's judgment of the prompt (weighted highest) with a deterministic
  feature score that acts as a non-lowerable safety floor; it degrades to
  feature-only when the analyzer is unavailable.

Two combinators compose the strategies: :class:`CompositeRouter` (first
non-``None`` wins) and :class:`IntersectingRouter` (planes must agree, else
abstain).

Resilience layer: :class:`RetryPolicy` (backoff + jitter over the Bedrock
retryable-error classification, above boto3's adaptive retry), per-target
:class:`CircuitBreaker`, :class:`DegradationPolicy` (typed fallback), and the
:class:`RoutingEngine` that composes routing + failover + retry + circuit-break +
degrade and captures **prompt-cache-hit telemetry** (``cacheReadInputTokens`` /
``cacheWriteInputTokens``) to CloudWatch via ``agentic_harness.shared.observability``.

The same decision core also runs server-side as an AgentCore Gateway REQUEST
interceptor (:func:`make_interceptor_handler`).

Hooks up to ``agentic_harness.shared.contracts`` (types + ``PromptBinding``), ``agentic_harness.shared.config``
(config/region/secrets), ``agentic_harness.shared.observability`` (spans/events/metrics +
cache-hit), and ``agentic_harness.shared.prompts`` (per-target prompt resolution). The actual
model invocation and embeddings are injected seams, so the engine is
transport-agnostic and never imports application code.
"""

from importlib import import_module

from agentic_harness.control_plane.routing.abstention import (
    ROUTING_ABSTENTION_CODE,
    ROUTING_ABSTENTION_MESSAGE,
    ROUTING_ABSTENTION_TYPE,
    is_routing_abstention_response,
    remote_routing_abstention,
    routing_abstention_response,
)
from agentic_harness.control_plane.routing.errors import (
    ChainExhaustedError,
    CircuitOpenError,
    NoRouteError,
    RoutePlanValidationError,
    RoutingError,
    SemanticRoutingUnavailable,
    TargetInvocationError,
)
from agentic_harness.control_plane.routing.execution.engine import (
    RoutingEngine,
    extract_cache_usage,
)
from agentic_harness.control_plane.routing.governance.ports import RoutingGovernance
from agentic_harness.control_plane.routing.integrations.observability import (
    RoutingEvidenceSink,
    RoutingObservability,
)
from agentic_harness.control_plane.routing.plans.models import (
    CacheUsage,
    ComplexityAssessment,
    ComplexityContentSignal,
    ComplexityFeatureVector,
    ComplexityInput,
    ComplexityRouteDecision,
    ComplexitySource,
    ComplexityTier,
    DegradedResponse,
    DeterministicRouteDecision,
    ExemplarSet,
    RouteChain,
    RouteExemplarDefinition,
    RouteInvocationMode,
    RouteOutcome,
    RouteProvider,
    RouteRequest,
    RouteResult,
    RouteTarget,
    RoutingMode,
    SemanticRouteDecision,
    SemanticRouteMatch,
    SemanticRoutingMode,
)
from agentic_harness.control_plane.routing.resilience.circuit_breaker import (
    BreakerState,
    CircuitBreaker,
)
from agentic_harness.control_plane.routing.resilience.degradation import DegradationPolicy
from agentic_harness.control_plane.routing.resilience.failover import (
    FailoverPolicy,
    FailureDisposition,
)
from agentic_harness.control_plane.routing.resilience.fleet import (
    AvailabilityAction,
    BreakerFleetReader,
    BreakerSnapshot,
    BreakerSnapshotSink,
    RecoveryProbePort,
    TargetAvailabilityOverride,
    TargetAvailabilityOverrideStore,
)
from agentic_harness.control_plane.routing.resilience.retry import RetryPolicy, is_retryable
from agentic_harness.control_plane.routing.selection.complexity import (
    ComplexityEstimator,
    ComplexityPolicy,
    ContentComplexityAnalyzer,
    ContentWeightedComplexityCalculator,
    DeterministicComplexityCalculator,
    HybridComplexityCalculator,
    complexity_input_from_request,
)
from agentic_harness.control_plane.routing.selection.routers import (
    ComplexityRouter,
    CompositeRouter,
    DeterministicRouter,
    DeterministicRouteSelection,
    IntersectingRouter,
    PersistentSemanticRouter,
    RouteExemplar,
    Router,
    Rule,
    SemanticRouter,
    SemanticRouteStore,
)

_OPTIONAL_EXPORTS = {
    "apply_inference_target": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "apply_target": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "gateway_inference_definition": "agentic_harness.control_plane.routing.integrations.gateway.definitions",
    "make_interceptor_handler": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "model_target_manifest": "agentic_harness.control_plane.routing.integrations.registry",
    "registry_records_for_target": "agentic_harness.control_plane.routing.integrations.registry",
    "request_from_event": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "route_targets_from_config": "agentic_harness.control_plane.routing.integrations.gateway.definitions",
    "split_versioned_ref": "agentic_harness.control_plane.routing.integrations.gateway.definitions",
}


def __getattr__(name: str):
    """Load optional Gateway/Registry adapters only when requested."""

    module_name = _OPTIONAL_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(name)
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    # abstention
    "ROUTING_ABSTENTION_CODE",
    "ROUTING_ABSTENTION_MESSAGE",
    "ROUTING_ABSTENTION_TYPE",
    "is_routing_abstention_response",
    "remote_routing_abstention",
    "routing_abstention_response",
    # models
    "RouteRequest",
    "RouteTarget",
    "RouteProvider",
    "RouteInvocationMode",
    "RouteChain",
    "RouteResult",
    "RouteOutcome",
    "CacheUsage",
    "DegradedResponse",
    "ExemplarSet",
    "RouteExemplarDefinition",
    "SemanticRouteMatch",
    "SemanticRouteDecision",
    "SemanticRoutingMode",
    "RoutingMode",
    "ComplexityTier",
    "ComplexitySource",
    "ComplexityInput",
    "ComplexityFeatureVector",
    "ComplexityAssessment",
    "ComplexityContentSignal",
    "ComplexityRouteDecision",
    "DeterministicRouteDecision",
    "ComplexityPolicy",
    "ComplexityEstimator",
    "ContentComplexityAnalyzer",
    "ContentWeightedComplexityCalculator",
    "DeterministicComplexityCalculator",
    "HybridComplexityCalculator",
    "complexity_input_from_request",
    # routers
    "Router",
    "Rule",
    "DeterministicRouter",
    "DeterministicRouteSelection",
    "SemanticRouter",
    "PersistentSemanticRouter",
    "SemanticRouteStore",
    "RouteExemplar",
    "CompositeRouter",
    "IntersectingRouter",
    "ComplexityRouter",
    # resilience
    "RetryPolicy",
    "is_retryable",
    "CircuitBreaker",
    "BreakerState",
    "AvailabilityAction",
    "BreakerFleetReader",
    "BreakerSnapshot",
    "BreakerSnapshotSink",
    "RecoveryProbePort",
    "TargetAvailabilityOverride",
    "TargetAvailabilityOverrideStore",
    "DegradationPolicy",
    "FailoverPolicy",
    "FailureDisposition",
    "RoutingGovernance",
    # engine
    "RoutingEngine",
    "RoutingEvidenceSink",
    "extract_cache_usage",
    "RoutingObservability",
    # gateway interceptor
    "make_interceptor_handler",
    "request_from_event",
    "apply_target",
    "apply_inference_target",
    "gateway_inference_definition",
    "model_target_manifest",
    "registry_records_for_target",
    "route_targets_from_config",
    "split_versioned_ref",
    # errors
    "RoutingError",
    "NoRouteError",
    "ChainExhaustedError",
    "CircuitOpenError",
    "RoutePlanValidationError",
    "SemanticRoutingUnavailable",
    "TargetInvocationError",
]
