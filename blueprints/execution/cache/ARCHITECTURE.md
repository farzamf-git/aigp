# Architecture

## Configuration ownership

Cache feature settings belong to `agentic_harness.execution.cache.config`
(`BaseCachingConfig`). Consumer specializes and composes that model in
`src/example_application/configs/settings.py`; `agentic-config` remains the common loading and model
foundation rather than the owner of cache behavior.

```text
 identity / policy / trace context
                 |
                 v
          CacheIntegration
       authorize | evidence | events
                 |
 safe refs -> CacheKeyFactory
                 |
       +---------+-------------------+
       |                             |
       v                             v
   ExactCache                   SemanticCache
       |                             |
       +-- local / DynamoDB           +-- local / Valkey
       |                             +-- OpenSearch projection
       +-- SingleFlight
       +-- distributed fill contract
       |
   AsyncExactCache               AsyncSemanticCache

 tool invocation -> ToolCacheDecorator -> ExactCache
 prompt segments -> PromptCachePlanner -> provider-native cache point

 text -> CachedEmbeddingProvider -> ExactCache -> DynamoDB
                    |
                    +-----------------> Titan Text Embeddings V2 on miss
```

## Layers

1. **Models** define immutable cache policy, identity-safe scope, opaque key,
   stored entry, outcome, prompt plan, tool safety, and semantic decisions.
2. **Keying** canonicalizes caller-owned material in memory and immediately
   HMAC-digests it. Raw material is never placed in a key, backend item, event,
   metric, or exception.
3. **Backends** implement exact or vector entry storage. Every read enforces
   expiry in the application; provider cleanup is not the correctness boundary.
   Exact storage has an in-memory (`InMemoryCacheBackend`) and a DynamoDB
   implementation; vector storage has an in-memory (`InMemorySemanticBackend`,
   brute-force cosine with partition-first filtering, for tests and local dev),
   Valkey semantic-response, and OpenSearch Serverless projection
   implementations.
4. **Coordination** coalesces process-local misses through single-flight and
   defines opaque fenced lease contracts for cross-runtime fill ownership.
5. **Exact cache** implements cache-aside behavior and dependency-inverted
   validation/observability.
6. **Tool caching** applies a stricter safety envelope over exact caching.
7. **Prompt planning** evaluates provider/model capability, stable prefix token
   count, expected reuse, and requested TTL without formatting provider API
   requests.
8. **Semantic caching** performs vector lookup, threshold/mode decisions,
   decoding, current validation, writes, direct deletion, partition
   invalidation, and expiry purge. Valkey is the production low-latency
   semantic-response role. OpenSearch signs requests with SigV4 service `aoss`
   and remains the stable projection role for routing and future RAG.
9. **Embedding** is an injected protocol with an optional Titan Text Embeddings
   V2 adapter. `CachedEmbeddingProvider` adds HMAC-keyed exact reuse without
   storing raw text. The host decides which text is eligible to leave its
   boundary and supplies the identity/shared scope.
10. **Private certification** invokes the deployed application Runtime with a
    bounded operator-only contract. The Runtime exercises the same
    IAM-authenticated, TLS-only Valkey client as normal traffic, proves
    miss/write/hit, authority revocation before lookup, partition cleanup, and
    correlated telemetry. The operator never receives data-plane network access
    or cache credentials.
11. **Integration and profiles** inject one authorizer/evidence/event boundary
    into both exact and semantic services. Profiles let consumers select local,
    persistent-exact, or full production composition without importing backend
    construction into cache policy.
12. **Async façades** use `asyncio.to_thread`, including context propagation,
    to keep blocking SDK and vector-client work outside Runtime/Gateway event
    loops.

## Operation sequence

```text
authenticate -> identity/trace -> authorize
   -> exact lookup
      -> hit: validate -> return
      -> miss: optional semantic lookup
         -> approved advisory hit: validate -> return
         -> miss/shadow/refusal: source via Gateway/model/tool/retrieval
            -> validate -> exact write -> eligible semantic write
```

Tool caching is placed in the application tool facade before Gateway dispatch.
Model-response caching is placed in the application inference facade before
Gateway or direct Bedrock. Retrieval caching is placed before AgentCore Memory
or a vector/knowledge source. Prompt caching is checked by the model provider,
not by the application exact/semantic stores.

Semantic routing can reuse the embedding decorator and OpenSearch adapter in a
separate routing-owned index. Routing must authorize classification first and
validate returned exemplar/target references; caching never chooses a target.

## Backend role allocation

| Role | Preferred production backend | Ownership |
|---|---|---|
| Provider prompt prefix | Bedrock native prompt cache | Prompt/Gateway plans; provider serves |
| Exact model/tool/extraction/retrieval | DynamoDB | Cache capability |
| Semantic response/retrieval | ElastiCache for Valkey | Cache capability |
| Routing exemplars and future RAG | OpenSearch Serverless | Routing/RAG owns content; cache provides adapter mechanics |

The role binding is explicit through `BackendRoleBindings`; a product name is
never inferred from a cache class.

## The call stack

`ExactCache.get_or_load` is the single cache-aside decision point. Callers must
authenticate, establish identity, and authorize the operation before entering
the cache. Quoted strings are the emitted `CacheOutcome.reason` values.

```text
ExactCache.get_or_load(key, policy, loader, *, hit_validator, cache_loaded)
├─ ExactCache.get(key, policy, validator=hit_validator)          # first read
│  ├─ ExactCache._check_policy(key, policy)                      # class match; else ValueError
│  ├─ [not policy.enabled] -> BYPASS "policy-disabled"
│  ├─ backend.get(key) -> CacheEntry | None
│  │     └─ CacheEntry.is_expired(now): expired -> backend.delete + None (MISS)
│  ├─ [None] -> MISS "not-found"
│  ├─ codec.decode(entry.payload)                                # fail -> backend.delete + REJECTED "decode-failed"
│  ├─ [policy.validate_hits] ExactCache._validate(validator or self._validator, value, key, entry)
│  │     └─ [False/raise] -> backend.delete + REJECTED "validation-failed"
│  └─ HIT "validated-hit" -> ExactCacheResult
├─ [HIT] return initial
├─ [not policy.enabled] -> ExactCache.bypass(key, loader(), "policy-disabled")
├─ def load_once():                                              # only on a miss
│  ├─ ExactCache.get(key, policy, ...)                           # re-check: catch a racing leader's write
│  │     └─ [HIT] return raced
│  ├─ value = loader()                                           # authoritative source (model/tool/retrieval)
│  └─ ExactCache.put(key, policy, value, validator=cache_loaded or hit_validator)
│     ├─ ExactCache._check_policy(key, policy)
│     ├─ ExactCache._validate(cache_loaded or hit_validator or self._validator, value, key, None)
│     │     # [False] -> BYPASS "loaded-value-rejected"
│     ├─ codec.encode(value); len > policy.max_entry_bytes -> BYPASS "entry-too-large"
│     ├─ CacheEntry(created_at=clock(), expires_at=+ttl_seconds)
│     └─ backend.put(entry) -> WRITE "stored"
├─ [not policy.coalesce_misses] -> return load_once()
└─ SingleFlight.do(key.storage_key, load_once) -> (result, coalesced)
      ├─ leader: runs load_once(); future.set_result / set_exception
      ├─ follower: future.result()                               # shares the leader's value or exception
      └─ [coalesced] outcome.coalesced = True -> return result

handled cache outcomes -> ExactCache._result(...) -> CacheEvent -> event_hook
# policy mismatch and backend/loader/encoding exceptions propagate
```

The host may invoke the semantic plane after an exact miss:

```text
SemanticCache.lookup(query, *, mode, validator)
├─ [mode OFF] decide_semantic_match(query, None, mode) -> BYPASS "semantic-cache-disabled"
├─ backend.lookup(query) -> SemanticCandidate | None             # injected SemanticCacheBackend
│     └─ SemanticCandidate.is_expired(clock()) -> backend.delete + None
├─ decide_semantic_match(query, candidate, mode)                 # threshold / mode / authoritative
│     ├─ similarity < threshold -> would_hit False               # "below-similarity-threshold"
│     ├─ query.authoritative    -> would_hit True, served False  # "authoritative-output-refused"
│     └─ SERVE -> served True    / SHADOW -> served False
├─ [no candidate | not would_hit] -> MISS | BYPASS
├─ codec.decode(candidate.payload)                               # fail -> backend.delete + REJECTED "decode-failed"
├─ SemanticCache._validate(validator, value, key, entry)         # [False] -> REJECTED "validation-failed"
└─ [served] HIT / [shadow would-hit] BYPASS -> SemanticCacheResult
```

## Identity and access control

`agentic-cache` performs **no authentication and no authorization**. It never
decides who a caller is or whether an operation is permitted. It consumes an
*already-established* identity purely as opaque partitioning material for keys.
Identity in the cache is about **isolation**, not access control.

### How identity is used

The host establishes identity elsewhere (`agentic-identity`), then reduces it to
a `CacheScope` whose every identity-bearing field is an HMAC-SHA256 digest, never
a raw value:

```text
IdentityContext ──scope_from_identity()──▶ CacheScope
  tenant_id      ─HMAC─▶ tenant_digest      (^[0-9a-f]{64}$)
  subject_key    ─HMAC─▶ subject_digest
  agent_id       ─HMAC─▶ agent_digest
  job_id         ─HMAC─▶ job_digest
  authority(id,ver) ─HMAC─▶ authority_digest
```

`CacheKeyFactory.build` folds the scope into the final opaque key:
`digest = HMAC(secret, {class, scope, material})`. Identity is therefore *inside*
the key digest, and raw identity is used only transiently in memory before being
digested — it never reaches a key, a DynamoDB item, an OpenSearch document, a
telemetry event, or an exception message.

### What that translates to for security

- **Cross-identity isolation by construction.** Two callers with different
  identities produce different keys for the same logical request. One tenant
  cannot compute another tenant's key without both the other's raw identity
  value *and* the HMAC secret, so a cached extraction, model response, tool
  result, or semantic candidate can never be read across an identity boundary.
  The semantic backend also filters by the opaque identity/version partition
  *before* similarity, so vector reuse is isolated the same way.
- **Private by default, fail-closed.** `CacheScope` validation rejects a private
  scope with no identity digest and rejects a shared scope carrying digests, so
  sensitive data cannot be left unscoped by accident — opting out of isolation
  requires an explicit `CacheScope.public()`.
- **No raw PII in the cache plane.** Keys, backend records, metrics, events, and
  errors carry only digests or explicitly safe version references. A dump of the
  table, the vector index, or the telemetry reveals no identities.
- **The HMAC secret is the trust anchor.** Isolation is exactly as strong as the
  caller-owned ≥32-byte secret. The package never persists it; the host supplies
  it from a secret provider. Rotating it changes every key (and thereby
  invalidates the cache).

### What identity in the cache does NOT do

- A matching key is **not** an authorization decision — only evidence that a
  caller in the same identity scope previously stored the value.
- A cache hit **never** bypasses identity, authority, consent, or operation
  authorization. The required order is authenticate → establish identity →
  **authorize** → *then* cache lookup (see `## Operation sequence`). The cache
  sits behind the authorization gate; a host re-authorizes every operation,
  including one that will be served from cache.
- The cache is never a second, TTL-bounded copy of the policy engine. Making
  authorization decisions in the cache would create a stale shadow-authority;
  reducing identity to opaque partitioning material and authorizing before every
  lookup is what prevents the cache from becoming an access-control bypass
  (Design Principles 1 and 13; `BOUNDARIES.md`).

### Host responsibility: scope granularity

The cache isolates at whatever granularity the host encodes in the scope. A host
may deliberately vary this per cache class — e.g. a broad tenant/subject scope
for content-addressed extraction that is safe to reuse within a tenant, versus a
narrower job/application/authority scope for tool results and retrieval that must
not cross a job. The library enforces the chosen scope and defaults to private,
but choosing the correct scope for each class is the host's responsibility.

## Integration direction

Dependencies point inward:

```text
 application composition
    |      |       |
 identity prompts contracts observability
    \      |       |       /
          safe adapters
               |
          agentic-cache
```

`agentic-cache` does not import identity, prompt, contract, or observability
implementations. Optional adapters use structural typing and safe digests. This
prevents reverse imports and lets each AIGP capability evolve independently.

## Failure behavior

- Invalid policy and unsafe public scope fail closed during model validation.
- Expired records are always misses, even if DynamoDB or Valkey has not
  removed them.
- Backend failures propagate by default so the host can choose fail-open or
  fail-closed behavior at the correct business boundary.
- Telemetry-hook failures are isolated and never change cache behavior.
- Validation errors reject a hit and load from the authoritative source.
- Tool safety refusals bypass caching but still invoke the authoritative tool.
- Semantic certification fails when the canary cannot prove write/read/delete,
  when absence cannot be verified after cleanup, or when the private semantic
  plane is unreachable. Runtime telemetry remains supporting evidence, not a
  substitute for the VPC data-plane proof.
