# agentic-routing

Application-side governed routing, failover, and resilience for agentic LLM
traffic. It sits above AgentCore Gateway: routing selects an ordered target
chain; Gateway remains the authenticated, policy/interceptor-controlled
transport for every selected target.

Target (plan EXE-2): catalog models are called only through the Gateway
inference target; there is no direct Bedrock call in demo or prod. See [platform planes](../../../docs/platform-planes.html), [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Selects governed target chains through deterministic, semantic, persistent
  semantic, complexity, and intersecting routing.
- Applies retry, circuit breaking, failover, degradation, abstention, and
  failback policy without implementing Gateway transport.
- Revalidates target, contract, identity, health, cache, guardrail, and FinOps
  constraints before every permitted attempt.
- Provides synchronous and context-preserving asynchronous execution.
- Keeps Gateway and Registry adapters optional; the selection/resilience core
  installs with Config, Contracts, and Observability only.

## Package layout

```text
agentic_harness.control_plane.routing/
├── plans/                 immutable requests, targets, chains, outcomes
├── selection/             deterministic, semantic, complexity, intersection
├── resilience/            retry, circuit breaker, failover, degradation
├── governance/            injected authorization/validation/cache ports
├── execution/             sync + async routing engine
└── integrations/
    ├── observability.py   trace, event, metric, evidence adapter
    ├── registry.py        typed ModelTargetManifest projection
    └── gateway/
        ├── definitions.py canonical target definitions
        └── interceptor.py MCP and inference-HTTP interceptors
```

Legacy module imports remain compatibility facades. New code should import from
the package root or the ownership namespace. Consumers install
`aigp-agentic-harness`; the `gateway` extra adds the HTTP client dependency
used by Gateway transport, while capability selection remains a
`build_profile(...)` concern.

## Configuration ownership

`agentic_harness.control_plane.routing.config` owns `BaseRoutingConfig` and
`BaseRoutingTargetConfig`. Consumer subclasses and composes these reusable
settings in `src/example_application/configs/settings.py`; `agentic-config` owns only shared
configuration primitives.

## Governed route plans

- Typed targets carry provider, physical endpoint, API, Region, invocation mode, Gateway target,
  Registry record, contract, prompt, guardrail, credential-provider, workload
  identity, timeout, and version references.
- `gateway_inference_definition` maps a route target to the canonical
  `agentic_harness.control_plane.gateway.InferenceTargetDefinition`.
- `model_target_manifest` produces the Registry's typed admission manifest;
  `registry_records_for_target` is compatibility-only.
- `RoutingGovernance.production` requires explicit selection authorization,
  target authorization, chain validation, and request/response validation.

## Routing planes (all ours — not Bedrock's native prompt router)

- **Deterministic** (`DeterministicRouter`): a first-match rule table over a
  request's structured attributes (agent / task / tenant / prompt size / tags) →
  an ordered target chain. Fast, predictable, offline, zero model calls.
- **Semantic** (`SemanticRouter`): route by *meaning* — nearest-exemplar cosine
  similarity over embeddings (host wires Bedrock Titan embeddings via an injected
  `embed`). Tunable exemplars + threshold; declines below threshold so a
  `CompositeRouter` falls back to rules/default.
- **Persistent semantic** (`PersistentSemanticRouter`): consumes a versioned
  `ExemplarSet` and an injected vector-store seam. Cached candidates contain
  only exemplar/set ids and approved target references; every match is resolved
  against the active typed plan before it can route. `shadow` observes decisions,
  while `serve` makes a validated match authoritative.
- **Complexity** (`DeterministicComplexityCalculator`,
  `HybridComplexityCalculator`, `ContentWeightedComplexityCalculator`,
  `ComplexityRouter`): produces normalized, versioned feature and content
  evidence. The deterministic calculator is mandatory and defines a
  non-lowerable safety floor. A feature-only estimator receives the explicit
  PII-free `ComplexityInput`; a content analyzer may receive only
  host-authorized/redacted bounded text. Either may raise the route tier, never
  lower it. The router resolves tier references against the active plan and
  supports `off`/`shadow`/`serve`.
- **Joint routing** (`IntersectingRouter`): requires semantic meaning and
  complexity suitability to agree on a target. Conflicts return no chain. A
  host may define an explicit non-model fallback, but must not append an
  unconditional target that defeats the abstention; the consumer adoption
  escalates the application to human review.

AIGP owns the exact content-free `{type, code}` abstention contract and
its conversion helpers. Across consumer multi-runtime A2A calls, a specialist
serializes `NoRouteError` with that contract. The authenticated remote adapter
accepts only the exact shape and reconstructs `NoRouteError`; exception
messages, target identifiers, provider details, and policy details never cross
the Gateway boundary.

Semantic route selection has its own governance boundary. The engine calls
`authorize_route_selection` before an embedding cache, embedding provider, or
vector backend is consulted. Selected-target authorization still runs before
every cache lookup and every invocation attempt.

## Resilience layer

- `RetryPolicy` — exponential backoff + full jitter over the Bedrock
  retryable-error classification, layered above boto3's adaptive retry. Native
  Gateway throttles honor bounded `Retry-After`, retry only the same target, and
  are terminal after exhaustion so failover cannot bypass TPM/RPM policy.
- `CircuitBreaker` — per (provider, region, model), with exactly one in-flight
  half-open probe.
- `FailoverPolicy` — identity, policy, contract, guardrail, validation, and
  missing-resource outcomes are terminal; provider/transport failures may
  advance and are normalized as `TargetInvocationError`.
- `FailoverChain` (the `RouteChain`) — ordered targets tried in sequence.
- `DegradationPolicy` — an optional typed fallback (`DegradedResponse`) when the
  chain is exhausted. Without an enabled fallback, exhaustion raises the
  governed routing error instead of inventing an outcome.
- `RoutingEngine.invoke` / `invoke_async` — tie it together; `call(target,
  kwargs)` is the injected model invocation seam (host wires
  `agentic_harness.execution.inference`).

## Call stack — selection → binding → invocation

The engine never calls a model directly; it selects a target, **binds** the
selected model onto the outbound kwargs, then hands those to the host's injected
`call` seam. The consumer adapter also binds the selected physical AgentCore
Gateway target, so failover changes both model and network target. A single
routed request flows through these frames (a deterministic
route shown; semantic/complexity differ only in the `Router.route` frame):

```
RoutingEngine.invoke(request, call, converse_kwargs=…)          engine.py
│
├─ governance.authorize_route_selection(request)                governance seam (pre-route)
│
├─ Router.route(request) → RouteChain                           routers.py   ── SELECTION
│    e.g. DeterministicRouter.route()  →  route_explained()
│         (first-match rule table; chain.targets[0] is preferred,
│          bounded decision evidence is emitted separately;
│          the rest are ordered failover fallbacks — no model called yet)
│
├─ governance.validate_chain(chain)                             governance seam (fail-closed)
│
└─ for target in chain.targets:            # in failover order
   ├─ health_gate(target)?      → blocked ⇒ record + fail over   injected seam (optional)
   ├─ circuit_breaker.allow(key)?  → open ⇒ fail over            circuit_breaker.py
   │
   ├─ resolve_prompt(target)?  → merge prompt patch             injected seam (optional)
   │    # modelId overrides are rejected before auth/cache/transport
   ├─ target_kwargs["modelId"] = target.model_id                engine.py   ── ★ BINDING
   │    # the selected LLM is committed to THIS attempt's payload;
   │    # a failover re-binds the next target's model_id here.
   │
   └─ RoutingEngine._invoke_target(request, target, kwargs, call) engine.py
      ├─ governance.authorize(request, target)                  governance seam (pre-cache)
      ├─ governance.validate_request(request, target, kwargs)   governance seam
      ├─ governance.cache_lookup(...)   → hit ⇒ return (no call) governance seam
      │
      └─ call(target, kwargs)                                   ── INVOCATION (host seam)
         # the injected transport; AIGP does NOT own this.
         # It converts the target to agentic_harness.shared.contracts.InferenceTarget and
         # agentic_harness.execution.inference invokes exactly its endpoint/API/model.
         ├─ retry per RetryPolicy on retryable errors            retry.py
         ├─ governance.validate_response(...) + cache_store(...)  governance seams
         └─ extract_cache_usage(response) → observability         observability.py
```

Failure handling wraps the loop: `FailoverPolicy.classify` decides whether a
target failure advances to the next target or is terminal; `passthrough`
exceptions (e.g. a guardrail intervention) propagate unchanged; an exhausted
chain hits `DegradationPolicy.degrade` or raises `ChainExhaustedError`.

**Where the selected LLM is committed:** selection produces a `RouteChain`
(a value — nothing is called), but the model is bound to the request at
`target_kwargs["modelId"] = target.model_id` in `engine.py`, after the prompt
patch is checked for reserved-key overrides and before the injected `call` seam
runs. Routing owns *which model and binds it*; the host transport owns *how the
call physically travels*.

## Cache-hit telemetry → CloudWatch

The engine creates `routing.invoke` and `routing.target` spans in the current
end-to-end trace and emits bounded attempt, outcome, target-latency, circuit,
retry, failover, degradation, and prompt-cache token signals. Request, user,
session, and tenant identifiers never become metric dimensions.

Persistent semantic and complexity routing emit content-free decision evidence:
mode, reason, exemplar-set reference, exemplar-id digest/reference, similarity,
and whether the result was shadowed or selected, plus final/feature/content
scores and tiers, confidence, source, and analyzer/calculator/policy versions.
Raw request and exemplar text are never emitted.

## Gateway interceptor mode

`make_interceptor_handler(router)` can stamp or validate a selected model in a
Gateway REQUEST interceptor. MCP uses `mcp.gatewayRequest`; native inference
uses the separate base64 `http.gatewayRequest` contract and rewrites the model
as `{physicalTarget}/{modelId}`. Hosts using semantic routing pass the same
`authorize_route_selection` policy hook so authorization precedes embedding
cache, provider, and vector-store access. The interceptor does not own
retry/failover; those remain in the application-side engine.

## Cost model (routing only, ~1M calls/month)

Routing overhead **only** — not the downstream LLM inference the route invokes
(orders of magnitude larger, and the cost routing exists to *reduce*). Two things
dominate, neither being the routing math: the **Titan embedding** (semantic) and
the **content-judge LLM call** (complexity); the rule-table/cosine/feature math is
sub-millisecond (demo-measured).

**Per-call unit costs** (US East, 2026):

| Symbol | Unit cost | Meaning |
| --- | --- | --- |
| `L_req` | $0.20 / 1M | Lambda request charge |
| `L_cpu(m,d)` | `(m/1024)·(d/1000)·$1.6667e-5` /call | Lambda compute, `m` MB × `d` ms |
| `C_titan` | ~$1 / 1M | one Titan embedding (~50 tok @ $0.00002/1K) |
| `C_judge` | ~$450 / 1M | one Haiku content-judge (~250 in / 40 out tok) |
| `OCU_month` | ~$350–700 / mo | OpenSearch Serverless vector DB (fixed; 2 OCU dev → 4 OCU prod) |

**Formula and 1M-call cost, per router** (N = calls/month; app-logic = in-process
`RoutingEngine`, gateway = REQUEST-interceptor Lambda):

| Router | App-logic formula | App-logic @1M | Gateway formula | Gateway @1M |
| --- | --- | ---: | --- | ---: |
| **Deterministic** | `0` | **~$0** | `N·(L_req + L_cpu(128,2ms))` | **~$0.20** |
| **Semantic (in-memory)** | `N·C_titan` | **~$1** | `N·(L_req + L_cpu(256,60ms) + C_titan)` | **~$1.45** |
| **Semantic (persistent)** | `N·C_titan + OCU_month` | **~$351** | `N·(L_req + L_cpu(256,60ms) + C_titan) + OCU_month` | **~$352** |
| **Complexity (content-first)** | `N·C_judge` | **~$450** | `N·(L_hold(5s) + C_judge)` &nbsp;*(avoid)* | **~$471** |

Notes: Semantic embedding caching (HMAC exact reuse) drives `C_titan` toward $0 on
repeats (~$0.10/1M at 90% hit). Persistent mode's `OCU_month` is **fixed regardless
of volume** and dominates at low/medium traffic; the in-memory router has no such
floor (vectors live in process memory). Persistent mode is a host-composition
choice: this package only defines the `SemanticRouteStore` seam, and the consumer
adapter backs it with `agentic-cache` over OpenSearch Serverless. Complexity should run **in-process** — a
gateway interceptor holds the Lambda open for the whole ~5 s judge (`L_hold(5s)`
≈ $21/1M *on top of* the tokens). The Gateway API-invocation charge (~$5/1M) is the
**model-call transport**, incurred in both modes, so it is not attributed to routing.

Rates: AWS Lambda ($0.20/1M req + $0.0000166667/GB-s); Amazon Titan Text Embeddings
V2 (~$0.00002/1K tok); Claude Haiku 4.5 ($1/M in, $5/M out); OpenSearch Serverless
($0.24/OCU-hour). Demo-measured latency/token assumptions; figures rounded. Content
was rephrased for compliance with licensing restrictions.

## AIGP integrations

The core package requires reusable Contracts, Config, and Observability.
Gateway/Policies and Registry are optional extras and lazy imports. Prompts,
Identity, Health, Cache, Guardrails, FinOps, Inference, and Evaluation remain
injected production-profile integrations.

The consumer composition uses `agentic-cache` for HMAC-keyed exact embedding
reuse, Titan V2, and a dedicated OpenSearch Serverless exemplar index. The
canonical exemplar manifest remains routing/application-owned; the vector index
is a rebuildable cache projection rather than a Registry or policy authority.
The host's FinOps adapter reserves only real Titan misses, never embedding-cache
hits.

The consumer composition runs semantic routing in `serve` and complexity in
`shadow` initially. When both become authoritative, `IntersectingRouter`
requires them to agree. The optional Nova Micro estimator is a distinct logical
Registry/Contract/Prompt/Guardrail/FinOps route target over the single deployed
Bedrock Mantle connector and uses a dedicated non-recursive routing profile. It
receives only the allowlisted feature contract, uses no memory recall, adopts a
downscoped logical agent identity, and falls back to deterministic evidence when
unavailable or contract-invalid.

## Certification

The data-only manifest at `certification/manifest.json` registers stable
`control_plane.routing.*` adapters. It does not add the Testing capability to the
runtime package.

**Local evidence** proves deterministic/semantic/complexity selection,
abstention, target-plan validation, authorization-before-cache ordering,
retry/failover classifications, circuit/degradation behavior, and Routing's
actual Contracts, Gateway, Registry, Policies, and Observability adapters.

**Provider-live evidence** is a consumer-owned composed canary: Routing selects
an approved typed target, Gateway invokes it, Registry metadata resolves, and
the same journey records route/target/policy/trace evidence. Routing itself
owns no cloud resource, so a provider call without this composition does not
certify it. Identity, cache, health, FinOps, guardrails, and inference remain
separately owned injected checks.
