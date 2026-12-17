# Design Principles

1. **Cache is disposable acceleration.** It is never system-of-record data,
   authorization evidence, durable memory, or idempotency state.
2. **No raw PII in identity.** Keys, backend attributes, telemetry, and errors
   contain only HMAC digests or explicitly safe version references.
3. **Private by default.** A scope without an identity digest must be marked
   explicitly shared.
4. **Freshness is enforced on read.** Provider TTL deletion is asynchronous and
   cannot establish correctness.
5. **Version every assumption.** Prompt, contract, policy, model, tool, parser,
   and build references belong in key material when they affect the result.
6. **Validate after retrieval.** A hit can still be incompatible with a current
   contract or safety rule.
7. **Side effects are not cache reads.** Tool caching is restricted to
   successful, read-only, non-credential, non-authorization operations.
8. **Observability is injected and content-free.** The host owns tracing and
   metrics; this library emits only bounded classifications and timings.
9. **Coalesce, do not stampede.** Concurrent misses for one key share one source
   computation.
10. **Provider details stay at adapters.** Core policy is testable without AWS,
    OpenSearch, OpenTelemetry, or an agent framework.
11. **Semantic reuse proves itself first.** Shadow decisions precede serving,
    and thresholds are operation-specific evaluation artifacts.
12. **Explicit beats magical.** Cache eligibility, scope, TTL, validation, and
    bypass reasons are represented in types and outcomes.
13. **Authorization precedes acceleration.** A cache hit can bypass source I/O,
    never identity, authority, consent, or operation authorization.
14. **Persistent does not mean authoritative.** DynamoDB and OpenSearch can
    survive runtime replacement while every entry remains disposable and
    bounded by application-enforced freshness.
15. **Shared mechanics do not transfer ownership.** Routing can reuse embedding
    caches and vector adapters, but caching never labels an exemplar, validates
    a target plan, or decides where a request is sent.
16. **Roles precede products.** Exact, semantic-response, prompt-provider, and
    projection responsibilities are explicit bindings; consumers can replace a
    backend without changing cache policy.
17. **Async callers do not block their control plane.** Provider clients remain
    synchronous when appropriate, while reusable async façades move their work
    off Runtime, Gateway, API, MCP, and tool event loops.
18. **Cross-runtime fills are fenced.** Distributed coordination uses opaque
    lease keys, owner tokens, monotonic fences, bounded expiry, and conditional
    release; a process-local lock is never presented as distributed safety.
19. **Credentials remain outside adapters.** Connection metadata may be
    modeled, but IAM token minting, rotation, and secret storage stay with the
    host identity/credential boundary.
