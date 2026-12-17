# Boundaries

## This package owns

- Cache policy and outcome vocabulary.
- Opaque canonical/HMAC key construction.
- Exact backend protocols and local/DynamoDB implementations.
- Semantic backend protocol with local, Valkey, and OpenSearch Serverless implementations.
- Explicit backend-role bindings without infrastructure ownership.
- Explicit expiry, bounded local eviction, and process-local request coalescing.
- Distributed fill lease/fencing contracts without choosing the lease store.
- Provider-neutral prompt-cache capability planning.
- Tool-result cache safety checks.
- Persistent semantic-cache orchestration, decisions, expiry, and deletion.
- A SigV4 OpenSearch Serverless vector adapter and injected embedding protocol.
- A lazy Titan Text Embeddings V2 provider adapter.
- A provider-neutral cached-embedding decorator over exact cache-aside.
- Safe integration adapters and telemetry event models.
- Optional authorization-first gates for exact and semantic backend effects.
- Opaque journey/identity evidence on cache lifecycle events.
- A shared production integration boundary for authorization, evidence, and
  telemetry.
- Async-safe service façades for consumers with event loops.

## This package does not own

- User, workload, agent, or job authentication.
- Authorization, Cedar policy evaluation, consent, or credential vending.
- Prompt storage, composition, release, or rollback.
- Contract/schema ownership or guardrail execution.
- Tool registration, discovery, routing, quotas, or side-effect idempotency.
- Semantic route labels, exemplar approval, target-chain construction,
  similarity thresholds, or route authority.
- OpenTelemetry SDK/exporter configuration.
- Agent memory or source-of-truth persistence.
- Deciding which text may be embedded or which operation may serve a semantic
  hit.
- Vector infrastructure deployment, IAM token vending, or similarity calibration.
- Application-specific TTLs, freshness semantics, or invalidation events.
- Infrastructure deployment.
- Routing/RAG exemplar lifecycle, even when those modules reuse the OpenSearch
  adapter.

## Dependency constraints

- Core imports only the Python standard library and Pydantic.
- boto3/botocore are imported lazily when an uninjected AWS adapter is used.
- Integration helpers use duck typing; identity, prompts, contracts, and
  observability are optional dependencies and never reverse-import caching.
- Core cache adoption does not require Identity or Observability. Hosts inject
  an authorizer, evidence provider, and event sink independently.
- Production profiles require the authorizer/evidence/event integration;
  standalone and persistent-exact profiles remain independently adoptable.
- Valkey is accepted only through an injected binary-safe client or factory.
  Connection settings carry no password, IAM token, prompt, query, or raw
  identity.
- Backend records contain opaque digests, payload bytes, bounded safe metadata,
  and timestamps only.
- Application code chooses key material. The package never guesses which
  domain fields determine equivalence.

## Never-cache classes

The host must not use this package to cache bearer tokens, Web Access Tokens,
secret values, raw authentication headers, authorization decisions, consent
decisions, human approvals, mutable workflow state, side-effecting tool calls,
or unvalidated failed model/tool output.

## Authorization invariant

When configured, the authorizer runs before every backend read, write, and
revocation. This includes automatic cleanup of corrupt, invalid, or expired
entries. Evidence hooks are best-effort telemetry and can neither grant access
nor make a denied backend effect occur.

## Backend ownership invariant

Valkey semantic-response entries are disposable cache data. OpenSearch routing
or RAG documents are rebuildable projections owned by Routing or RAG. Reusing a
backend adapter does not transfer target selection, corpus approval, lifecycle,
or authority into the Cache capability.
