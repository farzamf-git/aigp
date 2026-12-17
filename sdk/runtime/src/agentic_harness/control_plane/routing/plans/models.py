"""Value types for governed route plans, requests, targets, chains, and results.

All immutable (``agentic_harness.shared.contracts.ImmutableSchema``), so a routing decision is a
hashable, shareable value. A :class:`RouteTarget` names *where* a request goes —
a provider + model/inference-profile + region — and optionally binds a
target-appropriate prompt (via ``agentic_harness.shared.contracts.PromptBinding``/``prompt_ref``)
and a guardrail name, so a failover to a different model can carry the right
prompt shape and guardrail with it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import (
    ImmutableSchema,
    InferenceApi,
    InferenceEndpoint,
    PromptBinding,
)
from agentic_harness.shared.observability import IdentityEvidence, JourneyContext


class RouteProvider(StrEnum):
    """Where a target is invoked. Providers the platform can reach."""

    #: Direct Bedrock Converse (bedrock-runtime), optionally via an inference profile.
    BEDROCK = "bedrock"
    #: Through the AgentCore Gateway's inference connector (bedrock-mantle / OpenAI-compat).
    GATEWAY = "gateway"


class RouteInvocationMode(StrEnum):
    """How a selected target is reached.

    Production model traffic uses ``GATEWAY``. ``DIRECT_TEST_ONLY`` exists for
    hermetic tests and explicitly cannot be mistaken for a production fallback.
    """

    GATEWAY = "gateway"
    DIRECT_TEST_ONLY = "direct_test_only"


class RoutingMode(StrEnum):
    """Whether a probabilistic routing plane is disabled, observed, or authoritative."""

    OFF = "off"
    SHADOW = "shadow"
    SERVE = "serve"


# Compatibility name retained for existing consumers. Complexity and semantic
# selection now share the provider-neutral RoutingMode vocabulary.
SemanticRoutingMode = RoutingMode


class RouteRequest(ImmutableSchema):
    """The routing inputs for one model call.

    Deterministic routing reads the structured attributes (``agent``, ``task``,
    ``tenant``, ``tags``, ``prompt_chars``); semantic routing reads ``text`` (the
    composed prompt / user content) to route by meaning. ``attributes`` carries
    any extra caller signals a rule may match on.
    """

    agent: str | None = None
    task: str | None = None
    tenant: str | None = None
    tags: tuple[str, ...] = ()
    prompt_chars: int = 0
    text: str | None = None
    journey: JourneyContext | None = None
    journey_id: str | None = Field(default=None, min_length=1, max_length=256)
    application_job_id: str | None = Field(default=None, min_length=1, max_length=256)
    identity_evidence: IdentityEvidence | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _canonicalize_journey(self) -> RouteRequest:
        values = {
            value
            for value in (
                self.journey.journey_id if self.journey is not None else None,
                self.journey_id,
                self.application_job_id,
            )
            if value is not None
        }
        if len(values) > 1:
            raise ValueError(
                "journey, journey_id, and application_job_id must identify the same journey"
            )
        resolved = next(iter(values), None)
        if self.journey is None and resolved is not None:
            object.__setattr__(self, "journey", JourneyContext(journey_id=resolved))
        if self.journey_id is None and resolved is not None:
            object.__setattr__(self, "journey_id", resolved)
        if self.application_job_id is None and resolved is not None:
            object.__setattr__(self, "application_job_id", resolved)
        return self


class RouteTarget(ImmutableSchema):
    """One destination for a request: provider + model + region (+ prompt/guardrail).

    ``model_id`` is the model or **cross-region inference profile** id (e.g.
    ``us.anthropic...`` / ``global.anthropic...``) so a single target can lean on
    Bedrock's own regional failover. ``prompt_ref`` / ``prompt_binding`` let a
    target carry the prompt version appropriate for its model family, and
    ``guardrail`` names the guardrail that should follow this route.
    """

    name: str
    provider: RouteProvider = RouteProvider.BEDROCK
    invocation_mode: RouteInvocationMode = RouteInvocationMode.GATEWAY
    endpoint: InferenceEndpoint = InferenceEndpoint.AGENTCORE_GATEWAY
    api: InferenceApi = InferenceApi.CONVERSE
    model_id: str
    region: str = "us-east-1"
    definition_version: str = "v1"
    gateway_target_ref: str | None = None
    registry_record: str | None = None
    contract_ref: str | None = None
    prompt_ref: str | None = None
    prompt_binding: PromptBinding | None = None
    guardrail: str | None = None
    guardrail_ref: str | None = None
    cost_profile_ref: str | None = None
    credential_authentication: str = "gateway_iam_role"
    credential_provider_ref: str | None = None
    audience: str | None = None
    actor_binding_refs: tuple[str, ...] = ()
    credential_scopes: tuple[str, ...] = ()
    credential_oauth_flow: str | None = None
    credential_allowed_workload_arns: tuple[str, ...] = ()
    credential_consent_required: bool = False
    workload_identity_ref: str | None = None
    cedar_policy_refs: tuple[str, ...] = ()
    rate_limit_refs: tuple[str, ...] = ()
    complexity_tiers: tuple[str, ...] = ()
    timeout_seconds: float = Field(default=60.0, gt=0, le=600)
    attributes: dict[str, Any] = Field(default_factory=dict)

    @property
    def ref(self) -> str:
        """Stable route-target reference used in traces, caches, and audits."""

        return f"route-target:{self.name}@{self.definition_version}"

    @property
    def gateway_target_name(self) -> str | None:
        """Return the physical AgentCore Gateway target named by the versioned ref."""

        if not self.gateway_target_ref:
            return None
        value = self.gateway_target_ref.removeprefix("gateway-target:")
        name, separator, version = value.rpartition("@")
        if not separator or not name or not version:
            return None
        return name


class RouteExemplarDefinition(ImmutableSchema):
    """One approved semantic example and its governed ordered target references."""

    exemplar_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    text: str = Field(min_length=1, max_length=16_384)
    target_refs: tuple[str, ...] = Field(min_length=1)
    labels: tuple[str, ...] = ()


class DeterministicRouteDecision(ImmutableSchema):
    """Bounded, content-free deterministic-routing evidence.

    The selected operational chain is deliberately not carried here. Target
    references are stable opaque identifiers suitable for traces, metrics, and
    evaluation without exposing model, credential, policy, or Gateway details.
    """

    reason: str = Field(min_length=1, max_length=96, pattern=r"^[a-z0-9-]+$")
    selected: bool = False
    used_default: bool = False
    rule_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=96,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )
    plan_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    plan_version: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )
    target_refs: tuple[str, ...] = ()


class ExemplarSet(ImmutableSchema):
    """Versioned, application-owned semantic-routing catalog."""

    set_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    version: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    plan_id: str = Field(min_length=1, max_length=128)
    plan_version: str = Field(min_length=1, max_length=64)
    embedding_model: str = Field(min_length=1, max_length=256)
    dimensions: int = Field(ge=1, le=8_192)
    exemplars: tuple[RouteExemplarDefinition, ...] = Field(min_length=1)
    content_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _unique_exemplars(self) -> ExemplarSet:
        ids = [item.exemplar_id for item in self.exemplars]
        if len(ids) != len(set(ids)):
            raise ValueError("semantic exemplar ids must be unique")
        return self

    @property
    def ref(self) -> str:
        return f"route-exemplars:{self.set_id}@{self.version}"


class SemanticRouteMatch(ImmutableSchema):
    """A persistent vector lookup result before target-reference resolution."""

    exemplar_id: str
    exemplar_set_ref: str
    target_refs: tuple[str, ...] = Field(min_length=1)
    similarity: float = Field(ge=0, le=1)


class SemanticRouteDecision(ImmutableSchema):
    """Content-free semantic decision safe for traces and evaluation."""

    mode: SemanticRoutingMode
    reason: str = Field(min_length=1, max_length=96, pattern=r"^[a-z0-9-]+$")
    selected: bool = False
    exemplar_id: str | None = None
    exemplar_set_ref: str | None = None
    similarity: float | None = Field(default=None, ge=0, le=1)
    target_refs: tuple[str, ...] = ()


class ComplexityTier(StrEnum):
    """A bounded assessment of how hard a request is."""

    SIMPLE = "simple"
    MODERATE = "moderate"
    COMPLEX = "complex"


class ComplexitySource(StrEnum):
    """How complexity evidence was produced."""

    DETERMINISTIC = "deterministic"
    MODEL_ASSISTED = "model-assisted"


class ComplexityInput(ImmutableSchema):
    """PII-free, explicitly allowlisted inputs to complexity assessment.

    Only sizes, counts, booleans, bounded labels, and application-declared risk
    are accepted. Raw prompts, caller identity, and protected attributes are not
    part of this contract.
    """

    input_chars: int = Field(default=0, ge=0, le=10_000_000)
    context_chars: int = Field(default=0, ge=0, le=10_000_000)
    modality_count: int = Field(default=1, ge=1, le=32)
    schema_depth: int = Field(default=0, ge=0, le=64)
    tool_hops: int = Field(default=0, ge=0, le=100)
    agent_hops: int = Field(default=0, ge=0, le=100)
    retrieval_breadth: int = Field(default=0, ge=0, le=10_000)
    verification_steps: int = Field(default=0, ge=0, le=100)
    ambiguity: float = Field(default=0, ge=0, le=1)
    declared_risk: float = Field(default=0, ge=0, le=1)
    structured_output: bool = False


class ComplexityFeatureVector(ImmutableSchema):
    """Normalized explainable features used by the deterministic calculator."""

    input_size: float = Field(ge=0, le=1)
    context_size: float = Field(ge=0, le=1)
    modalities: float = Field(ge=0, le=1)
    schema_depth: float = Field(ge=0, le=1)
    tool_hops: float = Field(ge=0, le=1)
    agent_hops: float = Field(ge=0, le=1)
    retrieval_breadth: float = Field(ge=0, le=1)
    verification: float = Field(ge=0, le=1)
    ambiguity: float = Field(ge=0, le=1)
    declared_risk: float = Field(ge=0, le=1)
    structured_output: float = Field(ge=0, le=1)


def _validate_bounded_labels(reasons: tuple[str, ...]) -> None:
    """Reason codes are short, lowercase, hyphen/alnum labels — never free text."""

    if any(
        not reason
        or reason != reason.lower()
        or len(reason) > 96
        or any(not (char.isalnum() or char == "-") for char in reason)
        for reason in reasons
    ):
        raise ValueError("complexity reason codes must be bounded lowercase labels")


class ComplexityContentSignal(ImmutableSchema):
    """Bounded, content-free result of analyzing the prompt's actual content.

    An injected content analyzer reads the prompt text (e.g. via an LLM) and
    judges intrinsic difficulty — is it deep research, multi-hop reasoning,
    multi-step synthesis, etc. It returns ONLY this bounded evidence (a tier,
    a score, a confidence, and short lowercase reason-code labels such as
    ``deep-research`` / ``multi-hop``); the raw prompt never leaves the analyzer,
    so nothing PII-bearing is stored or serialized here.
    """

    tier: ComplexityTier
    score: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    reason_codes: tuple[str, ...] = Field(default=(), max_length=8)
    analyzer_version: str = Field(
        default="content-complexity-v1",
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )

    @model_validator(mode="after")
    def _bounded_reasons(self) -> ComplexityContentSignal:
        _validate_bounded_labels(self.reason_codes)
        return self


class ComplexityAssessment(ImmutableSchema):
    """Versioned, content-free complexity evidence.

    Carries the deterministic feature evidence (``features``) AND, when a content
    analyzer was consulted, the bounded prompt-content evidence (``content_tier``,
    ``content_score``, ``content_reason_codes``). The final ``tier``/``score``
    retain the deterministic feature tier as a non-lowerable safety floor;
    ``source`` records whether a content analyzer contributed.
    """

    tier: ComplexityTier
    score: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    reason_codes: tuple[str, ...] = Field(min_length=1, max_length=8)
    features: ComplexityFeatureVector
    calculator_version: str = Field(pattern=r"^[a-zA-Z0-9_.:/-]+$")
    feature_policy_version: str = Field(pattern=r"^[a-zA-Z0-9_.:/-]+$")
    source: ComplexitySource = ComplexitySource.DETERMINISTIC
    # Content-analysis evidence (present when an analyzer was consulted).
    content_tier: ComplexityTier | None = None
    content_score: float | None = Field(default=None, ge=0, le=1)
    content_confidence: float | None = Field(default=None, ge=0, le=1)
    content_reason_codes: tuple[str, ...] = Field(default=(), max_length=8)
    content_analyzer_version: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )
    # The deterministic feature-only tier/score, retained for transparency after
    # blending with content.
    feature_tier: ComplexityTier | None = None
    feature_score: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _bounded_reasons(self) -> ComplexityAssessment:
        _validate_bounded_labels(self.reason_codes)
        _validate_bounded_labels(self.content_reason_codes)
        content_evidence = (
            self.content_tier,
            self.content_score,
            self.content_confidence,
            self.content_analyzer_version,
        )
        if any(value is not None for value in content_evidence) and not all(
            value is not None for value in content_evidence
        ):
            raise ValueError("content complexity evidence must be complete")
        if not any(value is not None for value in content_evidence) and self.content_reason_codes:
            raise ValueError("content complexity reason codes require content evidence")
        if self.content_tier is not None and self.source is not ComplexitySource.MODEL_ASSISTED:
            raise ValueError("content complexity evidence requires model-assisted source")
        if (self.feature_tier is None) != (self.feature_score is None):
            raise ValueError("feature complexity evidence must include tier and score")
        return self


class ComplexityRouteDecision(ImmutableSchema):
    """Content-free complexity decision safe for traces and evaluation.

    Records versioned evidence and whether the router acted on it (``serve``) or
    only observed it (``shadow``), carrying target references, the blended and
    per-source (feature vs content) evidence, and bounded reason-code labels —
    but never the raw prompt content.
    """

    mode: SemanticRoutingMode
    reason: str = Field(min_length=1, max_length=96, pattern=r"^[a-z0-9-]+$")
    selected: bool = False
    tier: ComplexityTier | None = None
    score: float | None = Field(default=None, ge=0, le=1)
    confidence: float | None = Field(default=None, ge=0, le=1)
    calculator_version: str | None = None
    feature_policy_version: str | None = None
    source: ComplexitySource | None = None
    target_refs: tuple[str, ...] = ()
    # Feature-only and content-only evidence behind the blended decision.
    feature_tier: ComplexityTier | None = None
    feature_score: float | None = Field(default=None, ge=0, le=1)
    content_tier: ComplexityTier | None = None
    content_score: float | None = Field(default=None, ge=0, le=1)
    content_confidence: float | None = Field(default=None, ge=0, le=1)
    reason_codes: tuple[str, ...] = Field(default=(), max_length=8)
    content_reason_codes: tuple[str, ...] = Field(default=(), max_length=8)
    content_analyzer_version: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_.:/-]+$",
    )

    @model_validator(mode="after")
    def _bounded_reasons(self) -> ComplexityRouteDecision:
        _validate_bounded_labels(self.reason_codes)
        _validate_bounded_labels(self.content_reason_codes)
        content_evidence = (
            self.content_tier,
            self.content_score,
            self.content_confidence,
            self.content_analyzer_version,
        )
        if any(value is not None for value in content_evidence) and not all(
            value is not None for value in content_evidence
        ):
            raise ValueError("content complexity decision evidence must be complete")
        if not any(value is not None for value in content_evidence) and self.content_reason_codes:
            raise ValueError("content complexity reason codes require decision evidence")
        if (self.feature_tier is None) != (self.feature_score is None):
            raise ValueError("feature complexity decision evidence must include tier and score")
        return self


class RouteChain(ImmutableSchema):
    """An ordered list of targets tried in sequence on failover.

    The first target is the preferred route; each subsequent target is a fallback
    attempted when the previous one fails in a failover-eligible way.
    """

    targets: tuple[RouteTarget, ...]
    plan_id: str = "default"
    plan_version: str = "v1"

    def __bool__(self) -> bool:
        return bool(self.targets)


class RouteOutcome(StrEnum):
    """How a routed invocation ultimately resolved."""

    OK = "ok"
    FAILED_OVER = "failed_over"
    DEGRADED = "degraded"
    EXHAUSTED = "exhausted"


class CacheUsage(ImmutableSchema):
    """Prompt-cache telemetry extracted from a Converse response's ``usage``.

    ``read``/``write`` are ``cacheReadInputTokens`` / ``cacheWriteInputTokens``.
    ``hit`` is ``read > 0``; ``ratio`` is read / (read + input) — how much of the
    input was served from cache.
    """

    read: int = 0
    write: int = 0
    input_tokens: int = 0

    @property
    def hit(self) -> bool:
        return self.read > 0

    @property
    def ratio(self) -> float:
        denom = self.read + self.input_tokens
        return (self.read / denom) if denom else 0.0


class RouteResult(ImmutableSchema):
    """The outcome of a routed invocation.

    ``target`` is the target that produced ``response`` (or the last attempted on
    exhaustion). ``attempts`` counts targets tried; ``cache`` carries the cache
    telemetry when available; ``degraded`` marks a graceful-degradation outcome.
    """

    target: RouteTarget | None
    outcome: RouteOutcome
    response: Any | None = None
    attempts: int = 1
    cache: CacheUsage | None = None
    reason: str | None = None
    plan_id: str = "default"
    plan_version: str = "v1"


class DegradedResponse(ImmutableSchema):
    """A defined fallback returned when every target failed.

    Lets a caller always receive a typed outcome (a canned/cached payload +
    reason) rather than an exception, when the degradation policy provides one.
    """

    payload: Any
    reason: str
