# Best Practices

## Start deterministic; add semantic only where meaning matters

Model most routing as a `DeterministicRouter` rule table over structured
attributes — it is fast, offline, and predictable, and a `default` chain
guarantees an answer. Reach for `SemanticRouter` only when the routing decision
truly depends on the *content* (e.g. classify a free-text request to a
specialist model), and compose them so rules win first:

```python
router = CompositeRouter([
    DeterministicRouter(mandatory_rules),
    SemanticRouter(exemplars, embed=titan_embed, threshold=0.6),
    DeterministicRouter([], default=(primary_target,)),
])
```

For persistent routing, keep the canonical `ExemplarSet` versioned outside the
vector backend. Use `PersistentSemanticRouter` with `shadow` before `serve`, and
resolve every returned target reference against the active typed plan.

## Make complexity deterministic first

Use `DeterministicComplexityCalculator` as the mandatory source of explainable,
offline evidence. Its input contract contains only sizes, counts, bounded
ambiguity/risk, and structured-output requirements. Never pass raw prompts,
identity, PII, or protected attributes to the deterministic calculator or
feature-only estimator.

```python
calculator = HybridComplexityCalculator(
    DeterministicComplexityCalculator(versioned_policy),
    optional_estimator,
)
router = ComplexityRouter(calculator, tier_targets, targets, mode="shadow")
```

An optional model estimator must use a dedicated governed target and strict
structured-output contract, receive only `ComplexityInput`, have no advisory
memory, and never re-enter the route table it is helping evaluate. It may raise
the deterministic tier but may not lower it. Run in `shadow` before `serve`, and
calibrate score/tier thresholds in evaluation.

When intrinsic task meaning is required, wrap a content analyzer with
`ContentWeightedComplexityCalculator`. The host must authorize that analysis,
redact or tokenize disallowed fields, enforce model/Region egress policy, and
bound input size before invocation. Treat its output as untrusted structured
evidence: require consistent score/tier values, bounded reason codes, confidence
thresholds, and a versioned analyzer. Content may raise the deterministic tier
but cannot lower it or weaken deterministic confidence.

When meaning and difficulty both matter, use `IntersectingRouter` so both planes
must agree. Tier chains may contain governed failover targets, but no-common-target
intersection is an abstention: do not append an unconditional model chain that
defeats it. Preserve no route or map it to an explicit non-model safe outcome,
such as human review. Keep every mapping within the active
Registry/Contract-backed target plan.

## Keep the model call and embeddings as seams

Wrap your inference call in a `(target, converse_kwargs) -> response` callable and
hand it to `invoke`; wrap Titan in a `(text) -> vector` callable for the semantic
router. The engine never imports `agentic_harness.execution.inference`, so the two stay decoupled
and the engine is unit-testable with fakes:

```python
def call(target, kwargs):
    return route_converse({**kwargs, "modelId": target.model_id}, region=target.region)
```

## Define immutable, versioned target plans

Give every target its own Gateway target, Registry record, contract, prompt,
guardrail, credential/workload references, Region, timeout, and version.
Validate the whole chain at startup/deployment; never accept a string-only
fallback list.

Provision exactly those physical Gateway targets. Address inference as
`{targetName}/{modelId}` so a selected or failed-over route cannot silently use
a generic connector. Generate Cedar action groups and TPM/RPM targets from the
same plan.

## Authorize before cache and before every attempt

Authorize route selection before reading a request-embedding cache, calling an
embedding provider, or querying a vector backend. Then authorize the selected
target before reading its response cache and before every attempt. Scope keys to
the actual identity and embedding model/dimensions; scope response keys to the
target/model/Region/contract/prompt/guardrail so a fallback response cannot be
replayed as a primary response.

## Treat the vector index as a projection

Keep the approved exemplar text, labels, set version, and target references in a
content-addressed application artifact. OpenSearch stores a rebuildable
projection containing vectors and bounded ids/references. Never let a cached
candidate introduce a target not present in the active Registry-validated plan.

## Scope the circuit breaker narrowly

The engine keys breakers by `provider:region:model_id` for good reason:
throttling on one region/model must not shed load off a healthy one. If you build
your own keys, keep them at least that granular.

## Tune retry as a cross-provider budget, not a replacement

`RetryPolicy` sits *above* boto3 adaptive retry. Keep `max_attempts` small (3 is
the default) so you fail over rather than hammering a degraded target, and rely on
full-jitter backoff to avoid retry storms. Add provider-specific retryable error
names via `extra_retryable` rather than widening the default set.

Treat Gateway native quota rejection specially: honor a bounded `Retry-After`
against the same target, then stop. Do not fail over because the quota may be
scoped to the initiating user or agent and another target would be a governance
bypass.

## Give degradation a real terminal rung

Express cheaper-model fallbacks as extra targets in the chain; use
`DegradationPolicy(fallback=...)` for the *terminal* rung — a cached answer or a
safe canned payload (for the consumer app, an escalate-to-human outcome). Without
a fallback the engine raises `ChainExhaustedError`, which is the right default
when there is no safe degraded answer.

## Treat `passthrough` exceptions as outcomes

Pass `passthrough=(GuardrailIntervention,)` so an intervention propagates
unchanged instead of triggering failover. Catch it at the caller and route the
phase to human review. Never widen `passthrough` to include provider errors — that
would defeat failover.

## Observe the route and watch the cache

The engine emits routing/failover/degradation events and per-route cache-hit
counters out of the box. Build a CloudWatch dashboard on
`agentic.routing.cache.hits` and the `cache.read_tokens` / `write_tokens`
counters dimensioned by model + route + region — it is the fastest way to see
which routes benefit from prompt caching and to alarm on a cache-hit-rate drop.

## Keep Gateway and routing responsibilities separate

Use the application engine for route selection/failover and Gateway for
transport, Cedar/interceptor checks, identity propagation, and TPM/RPM limits.
An interceptor can reject or stamp an invalid decision, but should not implement
another retry/failover state machine. If the interceptor itself performs
semantic selection, inject route-plan authorization before it can consult
embedding caches, providers, or vector storage.

Use the correct interceptor protocol. MCP request bodies are structured under
`mcp.gatewayRequest`; inference request bodies are base64 JSON under
`http.gatewayRequest`. Never reuse the MCP envelope for inference.

## Require production governance explicitly

Use `RoutingGovernance.production(...)` in deployed applications. Its mandatory
selection authorization, plan validation, target authorization, and
request/response validation hooks fail at composition time if omitted. Reserve
`unrestricted_for_tests()` for isolated tests.

## Keep request shaping in your adapter

The engine merges only the `resolve_prompt` patch per target. Do any other
request shaping (system prefixes, prompt-cache markers) in your adapter before
calling `invoke`, so the engine's contract stays predictable across targets.

## Certification evidence

- Prove route selection, abstention, authorization ordering, retry/failover,
  and adapter projections locally before invoking a provider.
- Keep route evidence content-free and bind it to the current plan, target
  reference, source fingerprint, and journey correlation.
- Certify provider-live behavior only through the composed Registry → Routing
  → Gateway path; do not mistake a direct model call for Routing evidence.
- Require separately owned Identity, Cache, Health, FinOps, Guardrail, and
  Inference evidence where those callbacks are enabled.

## Production agent operating patterns

- If a caller already selected a typed API method, MCP tool, UI command, event,
  or scheduled operation, bypass semantic routing and resolve the contract-owned
  operation deterministically.
- Do not add an agent hop merely to rename or relay a known operation. A route
  should add capability, trust isolation, locality, resilience, or independent
  verification.
- Publish bounded route-shape evidence: deterministic/semantic mode,
  abstention, attempted targets, agent/model hops, and classifier invocation.
- Gate route shape in evaluation so routing complexity cannot grow silently
  while answer-quality tests continue to pass.
