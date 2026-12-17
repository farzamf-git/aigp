# Agentic Memory

A framework-neutral memory library for agent systems. It separates short-term
events, curated long-term records, retrieval policy, revision-safe publication,
and AgentCore resource definitions so applications supply their own taxonomy,
curation rules, authorization, and prompt integration.

Target (plan CTL-8, BLD-1): two-level memory. The hub memory rules (namespace, retention, key) come from the signed bundle, and a use case can only add strategies, never remove them. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## What it does

- Stores bounded short-term interaction events and curated long-term memory
  records under application-defined namespaces.
- Retrieves memory through explicit policy, relevance, age, metadata, and
  context-size limits.
- Manages idempotent AgentCore memory publication and revision-safe lifecycle
  with provider-consistency barriers, without deciding what an application
  should remember.
- Adapts already-authorized retrieved records into authenticated Context
  fragments without exposing provider record identifiers.

## Configuration ownership

`agentic_harness.execution.memory.config` owns the reusable `BaseMemoryConfig` settings.
Consumer subclasses and composes them in `src/example_application/configs/settings.py`;
`agentic-config` supplies only shared configuration primitives.

## What it provides

- Immutable event, record, query, filter, batch-result, and revision models.
- Typed authorization requests identifying the exact operation and protected
  actor, session, namespace, record, or revision.
- Protocols for short-term storage, long-term storage, and revision ledgers.
- No-op and deterministic in-memory stores.
- Safe hierarchical namespace templates with bounded variables.
- `off`, `shadow`, and `advisory` retrieval with score, age, metadata, result,
  and context-size limits.
- Conditional in-memory and DynamoDB revision ledgers.
- Idempotent publication using stable AgentCore request identifiers and client
  tokens.
- A provider-neutral `MemoryConsistencyBarrier` port and an AgentCore
  `AgentCoreMemoryConsistency` adapter for acknowledged-before-visible writes
  and acknowledged-before-absent deletions. Its policy independently bounds
  write-visibility polling, delete attempts, and absence polling.
- Lazy, injectable AgentCore data- and control-plane adapters.
- First-class semantic, summary, user-preference, episodic, and custom AgentCore
  strategy specifications.
- Indexed metadata, record schemas, namespace keys, event expiry, KMS, execution
  role, Kinesis stream delivery, and exact `CreateMemory` serialization.
- Host-supplied event/span callbacks. The package imports no observability
  implementation and never emits content or queries through its own hooks.
- `GovernedMemoryStore`, which composes any provider with authorization-before-
  effect and safe `memory.read` / `memory.write` evidence.
- `MemoryIsolationPolicy`, which enforces tenant, actor, session, and approved
  shared-namespace boundaries from opaque host-supplied scopes without taking a
  dependency on a concrete identity provider.
- Batch deletion and deletion-before-invalidation/supersession so stale
  provider records cannot remain retrievable after lifecycle transitions.
- `MemoryPublisher` confirmation only after exact-namespace read visibility;
  invalidation and supersession only after stable exact-ID absence is
  confirmed. This treats AgentCore's authoritative record lookup separately
  from its eventually consistent namespace listing.
- Optional strict namespace-list convergence for consumers that must reuse or
  externally enumerate a namespace immediately after deletion.
- AgentCore deletion retries remain inside the provider consistency adapter.
  The publisher invokes that barrier once, so lifecycle and provider layers do
  not maintain competing retry budgets.
- Namespace-scoped lifecycle deletion using the exact namespace persisted in
  each revision, preserving isolation and the AgentCore Memory request contract.
- Opaque journey/identity evidence on retrieval, publication, invalidation, and
  supersession, including `memory.revision` lifecycle events.
- Local-first recertification for working memory, semantic learning memory,
  revision lifecycle ordering, governed tenant/actor isolation, and correlated
  privacy-safe evidence.

## Ownership-based package structure

```text
agentic_harness.execution.memory/
├── contracts/    immutable models, authorization requests, provider ports
├── tenancy/      namespace templates and validation
├── governance/   tenant isolation and authorization-before-effect
├── retrieval/    off, shadow, and advisory read policy
├── lifecycle/    revision ledgers and publication/deletion transitions
├── integrations/ source-owned Context Compilation adapter
└── providers/
    ├── local/     no-op and deterministic in-memory providers
    └── agentcore/ AgentCore clients, consistency, and resource specifications
```

The former flat modules remain compatibility exports. New code should import
from the root public API or the ownership package that owns the behavior.

## Multi-tenant authorization and evidence

Use `GovernedMemoryStore` at the provider boundary, or inject the same
authorizer/evidence provider into `PolicyMemoryRetriever` and `MemoryPublisher`.
Authorization runs before provider or revision-ledger effects. Event hooks are
best-effort and contain operation/status/count fields plus opaque references;
query text, memory content, actor/session IDs, credentials, and provider request
payloads are excluded.

The library does not authenticate users. A consumer supplies
`MemoryAccessContext` with opaque tenant/actor/session scopes and a
`MemoryAuthorizer`. This works with local workload identity, API keys, Cognito,
enterprise OIDC providers, AgentCore Identity, or another trusted identity
system. Scope values are excluded from telemetry; separate opaque references
provide correlation.

## Short-term and long-term memory

```python
from agentic_harness.execution.memory import (
    AgentCoreMemoryStore,
    EventPayload,
    MemoryEvent,
    MemoryQuery,
    RetrievalMode,
    RetrievalPolicy,
    PolicyMemoryRetriever,
)

store = AgentCoreMemoryStore("customerSupport-a1b2c3d4e5", region_name="us-east-1")
store.create_event(
    MemoryEvent(
        actor_id="tenant-a/user-42",
        session_id="session-7",
        payload=(EventPayload(text="Where is my order?", role="USER"),),
    )
)

retriever = PolicyMemoryRetriever(
    store,
    RetrievalPolicy(mode=RetrievalMode.ADVISORY, min_score=0.65),
)
outcome = retriever.retrieve(
    MemoryQuery(query="delivery preferences", namespace="/tenant-a/user-42/preferences")
)
```

## AgentCore resources and strategy types

```python
from agentic_harness.execution.memory import (
    AgentCoreMemoryControl,
    CustomMemoryStrategySpec,
    CustomStrategyConfiguration,
    EpisodicMemoryStrategySpec,
    EpisodicReflectionSpec,
    IndexedMetadataKey,
    MemoryResourceSpec,
    MetadataValueType,
    NamespaceKeySpec,
    NamespaceTemplate,
    PromptModelOverride,
    SemanticMemoryStrategySpec,
    SemanticOverride,
    SummaryMemoryStrategySpec,
    UserPreferenceMemoryStrategySpec,
)

scope = NamespaceTemplate(template="/tenants/{tenant}/actors/{actor}/facts")
resource = MemoryResourceSpec(
    name="ReusableAgentMemory",
    description="Reusable multi-strategy agent memory",
    event_expiry_days=14,
    encryption_key_arn="arn:aws:kms:us-east-1:123456789012:key/example",
    namespace_keys=(
        NamespaceKeySpec(key="tenant", regex_pattern="[a-z0-9-]+"),
        NamespaceKeySpec(key="actor", regex_pattern="[a-z0-9-]+"),
    ),
    indexed_keys=(
        IndexedMetadataKey(key="policy_version", value_type=MetadataValueType.STRING),
    ),
    strategies=(
        SemanticMemoryStrategySpec(name="facts", namespace_templates=(scope,)),
        SummaryMemoryStrategySpec(
            name="summaries",
            namespaces=("/shared/summaries",),
        ),
        UserPreferenceMemoryStrategySpec(
            name="preferences",
            namespaces=("/shared/preferences",),
        ),
        EpisodicMemoryStrategySpec(
            name="episodes",
            namespaces=("/shared/episodic/episodes",),
            reflection=EpisodicReflectionSpec(namespaces=("/shared/episodic",)),
        ),
        CustomMemoryStrategySpec(
            name="customFacts",
            namespaces=("/shared/custom",),
            configuration=CustomStrategyConfiguration(
                semantic=SemanticOverride(
                    extraction=PromptModelOverride(
                        model_id="model-id",
                        append_to_prompt="Extract only verified facts.",
                    )
                )
            ),
        ),
    ),
)
AgentCoreMemoryControl(region_name="us-east-1").create_memory(resource)
```

## Dependency rule

The capability depends on Pydantic, `agentic_harness.shared.contracts`,
`agentic_harness.shared.config`, and
`agentic-aws`. AWS adapters accept either a region string or `AwsEnvironment`,
including its optional endpoint override, and reuse the shared client factory.
boto3 remains an optional lazy fallback when no explicit environment or
injected client is supplied. The package must not import application code,
deployment code, settings, identity implementations, prompt code, or an
observability SDK.

See [ARCHITECTURE.md](ARCHITECTURE.md), [DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and [BEST_PRACTICES.md](BEST_PRACTICES.md).

## Certification

The canonical `certify-state` matrix contains five required Memory probes:

- `state.memory.working`
- `state.memory.learning`
- `state.memory.lifecycle`
- `state.memory.governance`
- `state.memory.observability`

Run the same checks without AWS first:

```bash
uv run --no-sync python -m example_application.scripts.live_validation.memory_recertification_canary \
  --run-id memory-recertification-local
```

When no retained Consumer foundation exists, the bounded live form creates one
temporary semantic AgentCore Memory resource and one on-demand DynamoDB ledger,
runs the provider-dependent checks, and deletes both:

```bash
uv run --no-sync python -m example_application.scripts.live_validation.memory_recertification_canary \
  --run-id memory-recertification-live \
  --region us-west-2 \
  --apply \
  --artifact-dir build/live-validation/memory-recertification-live
```

The artifact is content-free and records local/live probe outcomes, provider
event count, cleanup state, and retained resources. The canary cannot retain
infrastructure.

Reusable local and provider-live proof boundaries are documented in
[CERTIFICATION.md](./CERTIFICATION.md).
