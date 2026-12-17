# Agentic Cache

`agentic-cache` is a framework-neutral caching library for agent systems. It
provides policy, keying, storage, coalescing, prompt-cache planning, exact-cache,
tool-cache, semantic-cache, validation, and observability seams without owning
application identity, authorization, prompts, contracts, telemetry, or memory.

Target (plan section 5.7): the cache is demo only. It is an optional agent blueprint with no journey step and is not part of the production set. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## What it does

- Provides exact, tool, model-response, prompt-planning, and semantic cache
  mechanics with canonical authorization-aware keys.
- Supports local, DynamoDB, Valkey, and OpenSearch backends plus expiry,
  validation, coalescing, and revocation-safe cache-aside flows.
- Provides synchronous services and async-safe façades for Runtime, Gateway,
  API, MCP, and tool event loops.
- Centralizes host authorization, evidence, and telemetry injection while
  leaving equivalence, eligibility, persistence, and invalidation policy with
  the consumer.
- Provides a governed Context-source cache adapter whose keys bind tenant,
  principal, agent, workload, job, authority revision, source version,
  purpose, destination, and operation; authorization still precedes every
  read and write.

## Ownership structure

```text
agentic_harness.execution.cache/
├── contracts/       immutable models, protocols, and backend-role bindings
├── keying/          canonical HMAC key and safe-reference construction
├── exact/           exact cache-aside service, codec, and async façade
├── semantic/        semantic decisions, service, embeddings, and async façade
├── prompt/          provider-native prompt-cache capability planning
├── src/example_application/tools/           read-only tool cache safety envelope
├── coordination/    local single-flight and distributed lease contracts
├── backends/
│   ├── local/       bounded exact and semantic development backends
│   ├── dynamodb/    persistent exact cache adapter
│   ├── valkey/      low-latency semantic-response cache adapter
│   └── opensearch/  persistent vector projection adapter
├── integrations/    identity, contracts, observability, and host hooks
└── profiles/        standalone, persistent-exact, and production composition
```

Legacy modules such as `agentic_harness.execution.cache.service`, `agentic_harness.execution.cache.models`, and
`agentic_harness.execution.cache.opensearch` remain compatibility exports. New consumers should
import from the package root or the ownership package.

## Installation

The base package remains dependency-free with respect to Valkey clients because
`ValkeySemanticCacheBackend` accepts an injected client:

```bash
uv add "aigp-agentic-harness==0.1.14"
```

Consumers using redis-py can install the convenience extra:

```bash
uv add "aigp-agentic-harness[valkey]==0.1.0"
```

The extra currently installs `redis>=8.1.0,<9`. It does not configure a
connection or mint IAM credentials. The host still constructs the client,
injects its refreshable credential provider, and passes it to the adapter.

Dependency extras are not automatically propagated through a parent package.
A Consumer/full-platform environment that uses the Valkey backend must therefore
add `aigp-agentic-harness[valkey]` (or an equivalent compatible redis-py dependency)
to its own resolved environment. Consumers that inject a different compatible
client do not need this extra.

## Configuration ownership

`agentic_harness.execution.cache.config` owns the reusable `BaseCachingConfig` settings.
Consumer subclasses and composes them in `src/example_application/configs/settings.py`;
`agentic-config` supplies only shared configuration primitives.

## What it provides

- Immutable cache class, scope, policy, key, entry, and outcome models.
- Canonical HMAC-SHA256 key generation that never stores raw key material.
- Bounded, thread-safe in-memory LRU storage with explicit expiry enforcement,
  for both exact entries and vectors (`InMemoryCacheBackend`,
  `InMemorySemanticBackend`) for tests and local development.
- A lazy, injectable DynamoDB backend with application-side expiry checks and a
  DynamoDB TTL attribute.
- An injected-client `ValkeySemanticCacheBackend` with HNSW vector search,
  partition-first filtering, per-entry expiry, direct deletion, partition
  invalidation, and bounded cleanup.
- Synchronous and asynchronous single-flight request coalescing.
- `AsyncExactCache` and `AsyncSemanticCache`, which move blocking provider
  clients off an async event loop while preserving Python context variables.
- Exact cache-aside reads with injected codecs, validation, and telemetry.
- Exact model-response, extraction, retrieval, embedding, metadata, and
  read-only tool cache classes with caller-owned equivalence policy.
- Provider/model-aware Bedrock prompt-cache planning, including minimum token
  thresholds, Claude five-minute/one-hour TTLs, and GPT-5.6 Responses explicit
  30-minute breakpoints.
- A tool-cache wrapper that refuses side effects, authorization decisions,
  credential operations, failures, and unsafe results.
- A persistent semantic-cache service with `off`, `shadow`, and `serve` modes,
  hit validation, expiry, deletion, and evaluation-ready decisions.
- A SigV4-signed OpenSearch Serverless vector backend and a lazy Amazon Titan
  Text Embeddings V2 provider. Both accept injected transports/clients.
- `CachedEmbeddingProvider`, an identity-scope-aware cache-aside decorator that
  reuses embeddings through `ExactCache`, HMAC keys, validation, and
  single-flight-capable backends without persisting raw text.
- Duck-typed adapters for safe identity scopes, prompt/contract references, and
  `agentic-observability` instrumentation.
- `CacheIntegration`, one production injection point for the current
  authorizer, opaque evidence provider, and content-free event sink.
- Backend role declarations and reusable `StandaloneCacheProfile`,
  `PersistentExactCacheProfile`, and `ProductionCacheProfile` composition.
- Fenced distributed fill-lease contracts for a host-provided DynamoDB, Valkey,
  or equivalent coordinator.
- Optional authorization-first gates and bounded `CacheEvidence` propagation
  for exact and semantic hit, miss, write, rejection, and revocation events.

## Authorization and evidence

`ExactCache` and `SemanticCache` can receive a shared `CacheIntegration` or
individual `authorize`, `evidence_provider`, and `event_hook` callbacks.
When configured, authorization runs before every backend
read, write, or deletion, including cleanup of expired or invalid entries. A
cached value therefore cannot bypass a current authorization decision.

`ProductionCacheProfile` requires the shared integration and checks that the
declared exact and semantic backend roles match the injected adapters. The
standalone profile keeps integrations optional for local tests and lightweight
consumers.

`CacheEvidence` carries only opaque journey, principal, workload, authority,
decision, and target references. It contains no credentials, raw cache key
material, request payload, prompt, tool result, or cached value. Identity and
Observability remain optional: standalone consumers can omit all three hooks.

## Basic exact caching

```python
from agentic_harness.execution.cache import (
    CacheClass,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    ExactCache,
    InMemoryCacheBackend,
)

keys = CacheKeyFactory(b"replace-with-at-least-32-secret-bytes")
scope = CacheScope.private(
    "document-extraction",
    tenant_digest=keys.digest_reference("tenant", "tenant-42"),
)
key = keys.build(
    cache_class=CacheClass.EXTRACTION,
    scope=scope,
    material={"document_sha256": "abc", "schema_version": "v3"},
)

cache = ExactCache(InMemoryCacheBackend(max_entries=1_000))
result = cache.get_or_load(
    key,
    CachePolicy(cache_class=CacheClass.EXTRACTION, ttl_seconds=3_600),
    lambda: {"applicant_count": 2},
)
```

The secret is caller-owned and should come from a runtime secret provider. It
is never persisted by this package.

## Request-flow placement

The host must call caching after authentication/authorization and before the
expensive provider:

```text
API or MCP
  -> authenticate caller/workload
  -> establish identity, authority, and trace correlation
  -> authorize the operation
  -> exact cache lookup
  -> semantic lookup after exact miss, when the operation permits it
  -> Gateway / model / tool / retrieval source on miss
  -> validate the result
  -> persist exact and eligible semantic entries
```

A hit bypasses Gateway/provider I/O, but never bypasses identity authorization
or current contract/safety validation. Prompt caching is provider-native:
`PromptCachePlanner` marks a stable prefix, the Gateway preserves or translates
the marker, and Bedrock determines the actual prompt-cache hit. Hosts must
version stable prompt content, verify that the active prefix exceeds the
selected model's minimum token threshold, and certify provider-reported cache
reads through the governed Gateway; a configured marker alone is not proof.

## Optional AIGP integrations

`scope_from_identity()` accepts an `agentic_harness.shared.identity.IdentityContext` or a
look-alike object without importing the identity package. It HMAC-digests
tenant, principal, agent, job, and authority references before returning a
`CacheScope`.

`reference_digest()` accepts prompt and contract references and emits only an
opaque digest. `ContractValidationHook` adapts callable validators or Pydantic
schema classes. `AgenticObservabilityHook` translates cache events into
low-cardinality events, counters, and latency histograms without including
payloads, raw identities, arguments, queries, or full cache keys.

## AWS storage rule

Use the in-memory backends (`InMemoryCacheBackend`, `InMemorySemanticBackend`)
for tests, local development, and process-local immutable metadata. Use
DynamoDB where exact entries must be shared across runtimes and survive process
replacement. Use `ValkeySemanticCacheBackend` for low-latency, disposable
semantic response/retrieval reuse. Use `OpenSearchServerlessSemanticBackend`
for stable, rebuildable routing and future RAG projections; its generic
semantic protocol remains compatible for migration, but production response
caching should bind the semantic-response role to Valkey.

For ElastiCache for Valkey, inject a binary-safe client configured for private
subnets, TLS, encryption at rest, IAM authentication, and Multi-AZ failover.
`ValkeyConnectionSettings` deliberately contains no password or IAM token; the
host client factory owns a refreshable credential provider. Every vector search
filters the opaque identity/version partition before KNN ranking, and Valkey
key expiry is supplemented by application-side candidate expiry validation.

For OpenSearch Serverless, isolate the collection with a VPC endpoint, KMS
encryption, IAM plus a data-access policy, and separate indexes by projection
owner. The adapter lazily and idempotently creates its index from the
VPC-connected workload; do not make a private collection public so an external
deployment resource can initialize it.

The consumer adoption certifies semantic caching through an operator-only
request to its deployed Runtime. That request uses the same private,
IAM-authenticated Valkey client as ordinary traffic and proves
miss/write/hit, authorization revocation before cache access, bounded partition
cleanup, and correlated telemetry. The operator never receives data-plane
network access, an IAM token, or a cache credential.

Routing may reuse these mechanisms for request/exemplar embeddings and a
dedicated semantic-route index. The canonical exemplar catalog, target labels,
threshold, and route authority remain outside this package; OpenSearch is only
a rebuildable projection.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md). Local and provider-live proof
boundaries are documented in [CERTIFICATION.md](CERTIFICATION.md).
