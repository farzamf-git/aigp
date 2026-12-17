# Design Principles

## 1. Mechanism here, policy injected

The engine owns *how* a request is routed — chain selection, retry, circuit
break, failover, degradation, cache-hit telemetry. It does not own *which* model
to call, *how* to embed, *where* config/region/secrets come from, or *which*
prompt a target needs. Those are injected seams (`call`, `embed`,
`resolve_prompt`, `fallback`, `observability`), so the same engine serves any
workload.

## 2. Routing planes we own, not Bedrock's native router

Routing is a policy surface the platform must own: cross-provider, inspectable,
and testable offline. So we own the routing planes — a deterministic rule table,
a semantic nearest-exemplar router, and a content-first complexity assessor —
rather than delegating to Bedrock's native prompt router (single model family,
opaque, no cross-provider control). The semantic plane routes by meaning but
through an injected `embed`, so it never hard-codes a provider and stays
offline-testable.

## 3. Compose AWS-native resilience, don't reinvent it

The retry policy layers *above* boto3's adaptive retry (a cross-provider budget,
not a replacement); a target's `model_id` can be a cross-Region inference profile
so Bedrock's own regional failover does work under us; cache-hit metrics land in
CloudWatch through the host's provider. We add only the cross-provider policy
layer AWS doesn't provide: rules, semantic routing, per-target breakers, and a
typed degradation rung.

## 4. Backoff with jitter, and don't amplify load

Retries use bounded exponential backoff with full jitter (per the AWS Builders'
Library guidance), and a per-target circuit breaker sheds load off a degraded
target fast so retries and failover never keep hammering it. Unknown errors
default to *not* retryable — prefer failover over blind same-target retries.

## 5. A caller always gets a defined outcome

Every routed call ends in a `RouteResult` (`ok` / `failed_over` / `degraded`) or,
only when the chain is exhausted and no degradation applies, a
`ChainExhaustedError`. The degradation policy is the terminal rung of the ladder
(preferred model → cheaper model → cached/prior → canned), turning exhaustion into
a typed `DegradedResponse` when the app provides a fallback.

## 6. Authorization and contracts cannot be bypassed by failover

Identity, policy, contract, guardrail, validation, and missing-resource failures
are terminal. A second model is not an alternate authorization path. Only
provider or transport health failures advance through the target chain.

Semantic selection is also an authorized operation: identity/policy checks run
before request-embedding cache access, Titan invocation, or vector lookup.
Target-specific authorization then runs again before target response caching or
Gateway dispatch.

## 7. Telemetry is fail-open; control flow is explicit

Observability never breaks a routed call — spans, events, and metric emission all
swallow their own errors. `extract_cache_usage` returns zeros for a malformed
`usage` block and never raises. The resilience control flow, by contrast, is
explicit and classified: retry-vs-failover-vs-degrade is a deliberate decision,
not a swallowed exception.

## 8. Importing never touches AWS

boto3, botocore, and the observability SDK are only reached lazily (inside
functions, behind the injected seams). Importing `agentic_harness.control_plane.routing` — to use the
engine, the routers, or the types — is free and side-effect-free, so it is safe in
tests and cold-start-sensitive Lambdas (including the interceptor).

## 9. Optional definitions; inject runtime ownership

The core installs with Contracts, Config, and Observability. Optional Gateway
and Registry adapters project one typed route target into canonical deployment
and admission definitions. Routing does not invoke Gateway, query Registry,
authorize identities, execute policies/guardrails, or access backends.
Application packages are never imported.

## 10. Application routing is authoritative

The in-process engine owns route selection, retry, failover, circuit breaking,
and failback. Gateway owns transport, target policy, interceptors, and rate
limits. An interceptor may validate or stamp a decision but never starts a
second independent failover controller.

## 11. Persistent semantic state is a projection

The application owns a versioned, content-addressed exemplar manifest. Caching
may persist embeddings and a vector-search projection, but a returned match is
never authoritative by itself: routing verifies exemplar-set compatibility and
resolves every target reference against the active Registry-validated route
plan. Unknown or stale references fail closed.

## 12. Agreement is fail-closed

When two authoritative routing planes are composed by intersection, both must
select a common governed target. No common target is a meaningful abstention, not
permission to append a deterministic model fallback. The host may preserve no
route or select an explicit non-model safe outcome such as human review.

## 13. Probabilistic evidence cannot lower the deterministic safety floor

Complexity models are advisory. Feature-only estimators receive the allowlisted
`ComplexityInput`; content analyzers receive only bounded, host-approved text.
Their structured evidence is versioned and validated, and may raise a route tier
when deterministic features miss intrinsic difficulty. It cannot lower the
deterministic tier, reduce its confidence, introduce a target, or bypass route
selection and target authorization.

## 14. Physical target identity is authoritative

The selected route binds both the model id and physical Gateway target. Runtime
wiring, Cedar action groups, rate limits, Registry admission, contracts, cache
scope, and traces derive from the same versioned target plan.

## 15. Quotas cannot be bypassed by failover

Native Gateway throttling may retry the same target with bounded back-pressure.
After that budget is exhausted it is terminal because its scope may be user,
agent, or target; another route is not an alternate quota bucket.
