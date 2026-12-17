# Best Practices

## Keys and scope

- Supply at least 32 random bytes to `CacheKeyFactory`; rotate with a key
  version in the namespace or material when required.
- Include every version that can change meaning: prompt content hash, output
  contract, model/inference profile, policy/guardrail, tool target, parser, and
  build.
- Use `scope_from_identity()` for sensitive entries. Never share entries across
  tenants or principals unless the source data is intentionally public.
- Do not log canonical material or place raw arguments in cache metadata.

## Freshness and invalidation

- Treat TTL as a maximum age, not a promise that a provider has deleted data.
- Prefer content-addressed extraction keys so a changed document naturally
  misses.
- Bind external-data results to provider snapshot/freshness references and keep
  them within the authorized job or decision window.
- Invalidate by changing versioned key material where possible; use direct
  deletion for revocation or data-subject erasure.
- Do not serve stale regulated data when its source is unavailable.

## Prompt caching

- Place stable instructions, examples, reference material, and tool definitions
  before dynamic identity, memory, time, and user content.
- Add a cache point only when the stable prefix meets the selected model's
  minimum token threshold and is expected to be reused at least twice during
  the TTL.
- Preserve byte-for-byte ordering and canonical formatting.
- Use one-hour TTL only for a capability that explicitly supports it.
- Measure provider cache-write and cache-read tokens; a planned checkpoint is
  not proof of a hit.

## Tool caching

- Declare side-effect and credential characteristics rather than inferring them
  from a tool name.
- Cache only successful, read-only responses that pass a caller-supplied safety
  classifier and current output validation.
- Never cache access-denied, throttling, timeout, or provider-error responses.
- Keep authorization and credential operations outside the cache entirely.

## Semantic caching

- Start in `shadow` mode and compare each would-hit candidate with the real
  response through the evaluation module.
- Calibrate thresholds per operation and data distribution.
- Require exact identity scope and policy/prompt/model/contract versions before
  applying vector similarity.
- Restrict serving to advisory, non-authoritative outputs.
- Never use semantic similarity for financial decisions, extracted facts,
  authorization, guardrail verdicts, or tool side effects.
- Use `InMemorySemanticBackend` for tests and local development; it is a
  faithful `SemanticCacheBackend` (partition-first filtering, expiry on read,
  normalized cosine) but process-local and brute-force, not for production.
- Use ElastiCache for Valkey for low-latency semantic response/retrieval cache
  entries. Require private connectivity, TLS, encryption at rest, IAM
  authentication, Multi-AZ failover, per-entry TTL, and partition-first vector
  filters.
- Inject a binary-safe Valkey client and a refreshable IAM credential provider.
  Never put a password/token in `ValkeyConnectionSettings`, logs, exceptions,
  cache metadata, or vector fields.
- Prefer HNSW for the production semantic-response index. Keep dimensions,
  vector type, distance metric, and normalization consistent with the
  configured embedding model.
- Keep Valkey disposable. Source records, approved exemplars, routing authority,
  durable memory, and evaluation datasets require their own owner.
- Use OpenSearch Serverless for stable routing/RAG projections when shared
  vector documents must survive cache replacement. Use a `VECTORSEARCH`
  collection, private VPC endpoint, SigV4, IAM `aoss:APIAccessAll`, and a
  scoped data-access policy.
- Bootstrap each index through `OpenSearchServerlessSemanticBackend` from the
  VPC-attached workload. Its lazy initializer is thread-safe and tolerates a
  concurrent creator in another runtime; keep the collection private during
  provisioning.
- Attach the AOSS VPC endpoint to a dedicated endpoint security group. Permit
  TCP/443 only from a cache-client security group shared by authorized
  workloads; do not add self-ingress to the runtime/client group.
- Filter vector search by opaque identity/version partition before similarity;
  do not retrieve globally and filter in application code.
- Use normalized embeddings and keep dimensions identical across the Bedrock
  embedding request, index mapping, and runtime configuration.
- Reuse `CachedEmbeddingProvider` for repeated semantic work. Include operation,
  provider/model, dimensions, and transient source text in HMAC key material;
  persist only the opaque key and validated vector.
- Use separate stores and lifecycles for semantic response reuse and governed
  routing exemplars. Valkey response/retrieval entries are disposable; the
  OpenSearch routing projection is rebuilt from a routing-owned manifest.
- Purge expired vector documents operationally even though every read also
  rejects expired candidates.

## Async and fill coordination

- Wrap blocking exact or semantic services with `AsyncExactCache` or
  `AsyncSemanticCache` in async Runtime, Gateway, API, MCP, and tool paths.
- Do not call a synchronous AWS/Valkey client directly from an event-loop
  handler. Preserve identity and trace context through the async façade.
- Use `SingleFlight`/`AsyncSingleFlight` only for one process. For expensive
  cross-runtime fills, implement `DistributedFillCoordinator` over a
  conditional-write store.
- Lease implementations must use opaque key digests, bounded expiry, monotonic
  fencing, owner-checked renew/release, and failure-safe cleanup. Never put raw
  prompt, tool arguments, identity, or payload data into a lease key.

## Model response and retrieval caching

- Authorize model or memory access on every request before checking a cache.
- Include the complete provider request, model, route, prompt, policy,
  guardrail, contract, authority, and build assumptions in exact key material.
- Cache only successful, non-intervened responses that pass the current output
  contract. Do not replay throttles, timeouts, denials, or partial streams.
- Semantic serving belongs only to explicitly approved advisory operations.
  Use exact-only caching for regulated extraction and decisions.

## Operations

- Bound local entry count and bytes.
- Enable single-flight for expensive loaders.
- Keep telemetry dimensions low-cardinality: cache class, outcome, backend, and
  reason category. Full key digests belong only in controlled diagnostic events
  when truly needed.
- Alert on hit-validation rejection, backend errors, unexpected prompt-cache
  writes without reads, and elevated source latency hidden by warm caches.
- Trace `authorize -> exact -> semantic -> source -> write` with the host's
  existing correlation key; never use tenant, subject, query, prompt, or full
  key values as metric dimensions.
- For semantic routing, trace `authorize selection -> embedding exact cache ->
  Titan on miss -> vector projection -> plan validation -> target authorization`.
- Test backend failure behavior and expiry with an injected clock.
- Export exact, Valkey semantic-response, OpenSearch projection, and provider
  prompt-cache health independently. One healthy plane must not mask another.

## Certification

- Run provider-neutral prompt planning and prompt artifact lifecycle checks
  locally before any managed-service probe.
- For each enabled exact class, prove write, cross-client persistence,
  identity-scope isolation, application-enforced expiry, and exact-key cleanup.
- Treat an enabled prompt cache with an unsupported configured model as a
  certification gap, not a successful no-op.
- Prove the active production prefix is eligible locally, then invoke the
  governed model route repeatedly with changing dynamic content after the cache
  point. Require provider-reported cache-read tokens; do not count request
  shaping or a cache-write signal alone as a live hit.
- Use run-scoped semantic partitions and synthetic vectors only. Cleanup may
  fall back to invalidating that exact run partition, but must never scan or
  invalidate a shared namespace.
- Prefer an operator-only Runtime request over direct Valkey access from a
  workstation. Exercise the application-owned IAM credential provider and
  normal governed retrieval path; require miss/write/hit, authorization
  non-bypass, bounded partition cleanup, and correlated telemetry.
