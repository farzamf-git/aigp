# Boundaries

## Depends on

- `agentic-contracts` — shared value types (`ImmutableSchema`) and `PromptBinding`
  (a `RouteTarget` can carry the prompt binding for its model family).
- `agentic-config` — config, region, and secret resolution for the host adapter
  building the route table (types only at this layer; no AWS at import).
- `agentic-observability` — backs the routing spans/events and the cache-hit
  counters. Imported lazily; a scoped instrumentation is defaulted so a caller
  that injects nothing still gets telemetry, and every hook is fail-open.
- Optional `gateway` extra: `agentic-gateway` and `agentic-policies` typed
  definitions/interceptor contracts; routing never invokes clients or deploys
  Cedar/rate limits.
- Optional `registry` extra: `agentic-registry` typed target admission; Registry
  never selects routes.
- The Python standard library.
- `boto3` / `botocore` at runtime only via the host's injected seams (never
  imported here).

## Must NOT depend on

- Any application package (`app`, `agentic`, `configs`, `deploy`, `ops`,
  `scripts`, `tools`, `utils`).
- `agentic-inference` — the model call is the injected `call` seam, and Titan
  embeddings are the injected `embed` seam, not imports.
- The selection/resilience core must not depend on Gateway clients/control-plane
  calls, Agent Registry clients, identity/policy engines, cache backends,
  guardrail execution, or evaluation runners. Optional `integrations/` modules
  may consume Gateway target-definition, Registry manifest, and policy-binding
  public types; they still perform no provider calls.
- `agentic-cache` implementations. Persistent semantic routing consumes
  injected embedding and `SemanticRouteStore` seams; the application composition
  connects them without creating a reusable-package dependency cycle.

A repository boundary test (`tests/unit/test_repository_architecture.py`)
enforces the no-application-imports rule.

## Owns

- The routing planes (`DeterministicRouter`, `SemanticRouter`,
  `PersistentSemanticRouter`, `ComplexityRouter`, `CompositeRouter`,
  `IntersectingRouter`) and
  their value types (`RouteRequest`, `RouteTarget`, `ExemplarSet`, semantic
  match/decision, `DeterministicRouteDecision`/`DeterministicRouteSelection`,
  `ComplexityTier`/`ComplexityAssessment`/`ComplexityContentSignal`/`ComplexityRouteDecision`,
  `RouteChain`, `RouteResult`, `RouteOutcome`, `DegradedResponse`, `CacheUsage`).
- The resilience layer: `RetryPolicy` + `is_retryable` (Bedrock classification),
  the per-target `CircuitBreaker`, and the terminal `DegradationPolicy`.
- The `RoutingEngine` composition (route → retry → circuit-break → failover →
  degrade) and `extract_cache_usage`.
- `RoutingGovernance` lifecycle hooks, including pre-route authorization, and
  terminal-vs-failover classification.
- Optional mapping of route targets to canonical Gateway definitions and typed
  Registry manifests.
- `RoutingObservability` — routing events + prompt-cache-hit telemetry
  (`llm_cache` event + `cache.read_tokens`/`write_tokens`/`hits` counters).
- The optional Gateway REQUEST-interceptor adapter for both MCP and inference
  HTTP contracts (`make_interceptor_handler`, `request_from_event`,
  `apply_target`, `apply_inference_target`) and the routing error taxonomy.
- The bounded, content-free routing-abstention envelope and local/remote
  conversion helpers. Applications may re-export it but must not redefine it.

## Does NOT own

- The concrete model invocation / Converse call — that is `agentic_harness.execution.inference`,
  reached through the `call` seam.
- The embedding model — Bedrock Titan is wired by the host into the `embed` seam.
- The optional complexity-estimator model and its deployment. Routing owns the
  deterministic calculator, feature/evidence contracts, safe model-composition
  rule, tier→chain mapping, threshold, and mode; the host owns the dedicated
  governed invocation target.
- Embedding caching and persistent vector storage — owned by `agentic-cache`;
  routing owns only exemplar meaning, target references, threshold, and mode.
- The prompt catalog / versions — that is `agentic_harness.shared.prompts`, reached through the
  `resolve_prompt` seam.
- The guardrail policy — that is `agentic_harness.governance.guardrails`; interventions arrive as a
  `passthrough` exception the engine propagates unchanged.
- Target discovery — Registry catalogs/resolves definitions; routing consumes a
  validated plan and never selects by Registry capability.
- Application config, region defaults, and the degradation payload content — those
  live in the app adapter.
- Observability implementation — injected (defaults to `agentic_harness.shared.observability`).

## Consumed by

- The consumer adapter builds the typed plan from `settings.routing`, validates
  Registry/Contract/Prompt/Guardrail references, authorizes each attempt,
  performs target-scoped cache access, and passes the selected
  `InferenceTargetDefinition` into Gateway transport.
- Optionally, a gateway REQUEST-interceptor Lambda that reuses the same routers
  for server-side enforcement.

## Certification ownership

Routing owns local, architecture, contract, and route-decision evidence. It
does not own provider resources or certify another capability through an injected
callback. The consumer owns composed provider-live assertions; Gateway owns the
network/policy boundary; Registry owns descriptions; Testing owns execution,
budget, retry, and evidence lifecycle.
