# Architecture

## Configuration ownership

Reusable routing-plan settings are owned by `agentic_harness.control_plane.routing.config`
(`BaseRoutingConfig` and `BaseRoutingTargetConfig`). Consumer specializes and
composes them in `src/example_application/configs/settings.py`; `agentic-config` provides the common
configuration foundation but does not own routing policy.

`agentic-routing` is a small set of composable pieces that sit between a caller
and the model providers. It decides *where* a request goes (routing planes we
own) and keeps traffic flowing when a provider degrades (a resilience layer that
composes AWS-native primitives). It reads no application config; every
application concern — the actual model call, embeddings, prompt resolution — is an
injected seam.

```text
agentic_harness.control_plane.routing/
├── plans/models.py
├── selection/{routers,complexity}.py
├── resilience/{retry,circuit_breaker,failover,degradation}.py
├── governance/ports.py
├── execution/engine.py
├── integrations/observability.py
├── integrations/registry.py
├── integrations/gateway/{definitions,interceptor}.py
├── errors.py
└── compatibility facades at the former flat module paths
```

## Layering

```
contracts + config + observability
                 │
        routing core package
                 │ optional typed adapters
      gateway/policies + registry
                 │ injected production seams
identity/cache/health/prompts/guardrails/finops/inference/evaluation
                 │
       consumer composition adapter
```

The base library does not import Gateway or Registry. Their optional adapters
provide one canonical target shape when installed; package-root exports load
them lazily for compatibility. It never calls their clients. Identity, policies,
guardrails, caching, inference, and evaluation remain injected/runtime or
evidence seams owned by their modules.

## The routing planes

Every plane produces a `RouteChain` (an ordered target list), so the resilience
layer treats them identically.

- **Deterministic** (`DeterministicRouter`) — a first-match `Rule` table over a
  request's structured attributes (agent / task / tenant / prompt size / tags). No
  model calls, offline, predictable. A `default` chain guarantees an answer.
  `route_explained()` additionally returns a `DeterministicDecision` (the chain
  plus which rule/index matched, or the default) so callers can explain the
  decision without re-walking the table.
- **Semantic** (`SemanticRouter`) — embeds the request `text` and matches it
  against labeled `RouteExemplar`s by nearest-exemplar cosine similarity.
  Embeddings come from an injected `embed` (host wires Bedrock Titan), so the
  module stays offline-testable and provider-agnostic. Below `threshold` it
  returns `None` (no confident opinion).
- **Composite** (`CompositeRouter`) — tries routers in order, first non-`None`
  wins. Use specific deterministic rules first, semantic second, and a separate
  deterministic default last. A deterministic router with a catch-all/default
  before semantic routing would prevent the semantic plane from running.
- **Persistent semantic** (`PersistentSemanticRouter`) — consumes a versioned
  `ExemplarSet`, injected embedding seam, and injected `SemanticRouteStore`.
  Store results carry approved target references, not arbitrary model ids.
  References outside the active target plan fail closed.
- **Complexity** — `DeterministicComplexityCalculator` projects a
  `RouteRequest` into a PII-free `ComplexityInput`, normalizes an explainable
  feature vector, and produces versioned score/tier evidence.
  `HybridComplexityCalculator` may consult an injected estimator but preserves
  the deterministic result on failure or low confidence and forbids a model
  downgrade. `ContentWeightedComplexityCalculator` may additionally inspect
  bounded host-approved request text to catch intrinsic difficulty missing from
  structured features. It validates tier/score consistency and may raise—but
  never lower—the deterministic tier. `ComplexityRouter` maps the resulting
  evidence to validated target references.
- **Intersection** (`IntersectingRouter`) — intersects chains from semantic and
  complexity planes when both are authoritative. No common target means no
  route. The host must preserve that abstention or use an explicit non-model
  safe outcome; an unconditional model target must not follow the intersection.
- **A2A abstention propagation** — `agentic_harness.control_plane.routing.abstention` owns the exact
  bounded error contract and conversion helpers. Consumer specialist runtimes
  use it to serialize `NoRouteError`; the remote adapter validates the whole
  envelope before reconstructing the typed exception, so the supervisor can
  escalate while provider and policy details remain inside the specialist.

This is deliberately **not** Bedrock's native prompt router (single model family,
opaque, no cross-provider control). We own the rules, exemplars, tiers, and
thresholds.

## The engine

`RoutingEngine.invoke` and `invoke_async` are the single decision point:

1. **Authorize selection** — the host authorizes use of the route plan before
   semantic embedding-cache, Titan, or vector-index access.
2. **Route** — the `Router` picks a `RouteChain`; no chain raises `NoRouteError`.
3. **Validate plan** — Registry, Contract, Prompt, and Guardrail references must
   match the typed Gateway definition.
4. **Per target** — consult the breaker, authorize the exact target, validate the
   request, check the identity-scoped target cache, then invoke through Gateway.
5. **Failover** — only provider/transport failures advance. Identity, policy,
   contract, guardrail, validation, and missing-resource failures are terminal.
6. **Success** — record breaker success, extract cache usage, emit telemetry, and
   return a `RouteResult` (`OK` for the first target, `FAILED_OVER` otherwise).
7. **Degrade** — chain exhausted ⇒ `DegradationPolicy` returns a typed
   `DegradedResponse` if it can, else the engine raises `ChainExhaustedError`.

A breaker key is `provider:region:model_id`, and only one caller may own the
half-open probe, so throttling on one leg never trips or stampedes a healthy one.
Gateway quota rejection retries the same target using bounded `Retry-After` and
then terminates; it never advances to a fallback that could evade the original
user/agent/target TPM/RPM bucket.

## The call stack

`RoutingEngine.invoke` is the single decision point. Per-target observability
events are condensed for readability.

```text
RoutingEngine.invoke(request, call, *, converse_kwargs)
├─ governance.authorize_route_selection(request)          # authorize before any embedding-cache / vector access
├─ router.route(request) -> RouteChain                     # empty -> NoRouteError
├─ obs.span("routing.invoke")
│  ├─ governance.validate_chain(chain)                     # Registry/Contract/Prompt/Guardrail refs vs Gateway def
│  └─ for target in chain.targets:                         # ordered failover
│     ├─ health_gate(target)                               # optional; blocked -> record_neutral, failover
│     ├─ breaker.allow(_breaker_key(target))               # provider:region:model_id; open -> failover
│     ├─ resolve_prompt(target)                            # per-target converse-kwargs patch; fail -> RoutePlanValidationError
│     └─ obs.span("routing.target")
│        └─ RoutingEngine._invoke_target(request, target, kwargs, call)
│           └─ while retryable:
│              ├─ governance.authorize(request, target)              # per-target authz precedes cache
│              ├─ governance.validate_request(request, target, kwargs)
│              ├─ governance.cache_lookup(request, target, kwargs)   # attempt 1 only
│              │     └─ [hit] governance.validate_response(...) -> return (cached, True)
│              ├─ call(target, kwargs) -> response                   # host-supplied target invocation
│              ├─ governance.validate_response(request, target, response)
│              ├─ governance.cache_store(request, target, kwargs, response)
│              └─ [error] retry.should_retry / retry.backoff -> time.sleep, else raise
│        ├─ except configured passthrough tuple: breaker.record_neutral -> re-raise
│        │     # constructor default is empty
│        └─ except: failover.classify(exc)
│              ├─ TERMINAL -> breaker.record_neutral -> raise
│              └─ FAILOVER -> breaker.record_failure -> next target
│     └─ [success] breaker.record_success -> extract_cache_usage(response)
│                  -> obs.record_cache_usage / record_target_attempt -> RouteResult(OK | FAILED_OVER)
└─ [chain exhausted] degradation.degrade(request, last_error)
      ├─ DegradedResponse -> RouteResult(DEGRADED)
      └─ None            -> raise ChainExhaustedError(attempts, last_error)
```

## Passthrough outcomes

Some exceptions are *outcomes*, not provider failures — a guardrail intervention
is the canonical case. The engine takes a `passthrough` tuple; those exception
types are re-raised **before** the general failover `except`, so an intervention
is never mistaken for a provider failure and turned into failover or exhaustion.
The app passes `passthrough=(GuardrailIntervention,)`.

## Cache and observability

Authorization happens before cache lookup. The cache key includes the selected
target/model/Region/Gateway/contract/prompt/guardrail references. `routing.invoke`
and `routing.target` join the active end-to-end trace; bounded metrics cover
attempts, outcomes, target latency, retries, circuit state, and Bedrock prompt
cache tokens. `RoutingBehaviorEvaluator` can assert target/failover behavior from
normalized `routing.target` span evidence.

## Interceptor mode

`make_interceptor_handler(router)` adapts the same decision core into an AgentCore
Gateway REQUEST interceptor: `request_from_event` builds a `RouteRequest` from the
gateway event, an optional `authorize_route_selection` hook runs before router
access, the router picks a chain, and `apply_target` rewrites the outbound request
to the chosen target, returned as
the appropriate transformed envelope. MCP uses `mcp.gatewayRequest`; inference
uses a base64 JSON `http.gatewayRequest` and rewrites `model` to
`{physicalGatewayTarget}/{modelId}`. This can validate or stamp the selected
target for non-Python callers. Failover stays an application-side concern; the
interceptor makes one decision per call.

## Seams

| Seam | Type | Supplied by (consumer app) |
| --- | --- | --- |
| `call` | `(target, converse_kwargs) -> response` | wraps `example_application.agentic.inference.route_converse` with `target.model_id` |
| `embed` (SemanticRouter) | `(text) -> vector` | Bedrock Titan embeddings via `agentic_harness.execution.inference` |
| `estimator` (optional) | `(ComplexityInput) -> ComplexityAssessment \| None` | dedicated governed model target; feature contract only |
| `content analyzer` (optional) | `(authorized_text) -> ComplexityContentSignal \| None` | governed, bounded host adapter; authorization/redaction/egress remain host-owned |
| `SemanticRouteStore` | persistent nearest-exemplar lookup | consumer adapter over `agentic-cache`/OpenSearch Serverless |
| `authorize_route_selection` | `(request) -> None` | identity/policy decision on the versioned Gateway route plan |
| `resolve_prompt` | `(target) -> converse-kwargs patch` | `agentic_harness.shared.prompts` per target model family |
| `passthrough` | `tuple[type[Exception], ...]` | `(GuardrailIntervention,)` |
| `observability` | `agentic_harness.shared.observability` instrumentation | defaults to a scoped one; injected wins |
| `fallback` (DegradationPolicy) | `(request, last_error) -> payload \| None` | consumer escalate-to-human payload |
| `clock` (CircuitBreaker) | `() -> float` | defaults to `time.monotonic` |

## Certification boundary

Routing's deterministic certification covers selection, resilience, abstention,
governance ordering, and only the public adapters it actually imports:
Contracts, Observability, Gateway target definitions, Registry model-target
manifests, and policy bindings. Structural callbacks for Identity, Cache,
Health, FinOps, Guardrails, Prompts, and Inference remain consumer-owned and do
not become Routing dependencies.

Provider-live evidence is therefore a composed request through the selected
Gateway target, not a Routing-owned deployment. The consumer must correlate the
route decision with managed invocation evidence while preserving each
capability's ownership.
