# Agentic Context Compiler

Reusable, provider-neutral compilation of dynamic agent context into
least-privilege prompt and handoff views.

## What it does

- Defines typed source fragments, trust, instruction authority, temporal
  validity, sensitivity labels, destination contracts, and delegation manifests.
- Authorizes every fragment before optimization or cache use.
- Enforces mandatory source, slot, field, trust, sensitivity, lifetime, byte,
  token, and fragment limits.
- Provides deterministic rolling-window, projection, compaction, deduplication,
  relevance-ranking, reference-offloading, and position-aware tactics.
- Lets consumers register model-based summarization, query compression,
  retrieval reranking, or domain tactics through a stable protocol.
- Produces prompt-ready sections and content-free evidence with opaque Identity
  references.
- Produces replay-resistant `ContextBoundaryProof` records so prompt, model,
  and agent-handoff APIs can fail closed unless dynamic context was compiled or
  the caller explicitly declares and explains that no dynamic context exists.
- Lets applications select profiles, tactics, versions, and destination budgets
  through validated `ContextStrategyConfig` values loaded from their own YAML.
- Integrates structurally with Prompt runtime assembly while remaining usable
  for agent handoffs without a model.
- Defines governed external-source registration, trusted identity scope,
  provider-neutral query/result/citation/abstention contracts, and a fail-closed
  `ContextSourceService`.
- Authorizes before cache, budget, or provider access; cache hits avoid provider
  reservations, while cache misses reserve and settle through FinOps; validates authority,
  version, sensitivity, citation, freshness, and content before release.
- Supports callable and MCP providers directly, with owner-supplied adapters
  for Gateway, RAG, enterprise search, Cache, Identity, Guardrails, FinOps, and
  Observability.
- Lets each MCP provider map the provider-neutral source query into its exact
  tool input schema; `query` and `max_results` are defaults, not assumptions
  imposed on every server.

The compiler is part of the mandatory Core profile. A consumer can use the
Context package directly, combine it with selected capabilities, or adopt the
full platform.

## Integration ownership

- Memory owns `memory_records_to_context_fragments` after tenant isolation,
  authorization, retrieval policy, and revision selection.
- Durable Execution owns `durable_state_to_context_fragment` after checkpoint
  verification and state rehydration.
- Registry owns `registry_records_to_context_fragments` after governed
  discovery; its default projection excludes provider addresses and arbitrary
  attributes.
- HITL owns separate review-state and already-authorized review-payload
  adapters. The state adapter never dereferences `payload_ref`.
- Prompt Management owns `compile_runtime_prompt`, which keeps immutable prompt
  text as the provider-cacheable prefix and places dynamic compiled context
  after it.
- Identity/Policy supplies the authorizer; Observability receives only
  content-free evidence; applications own destination contracts and tactic
  selection.
- RAG owns managed corpora and released evidence. Its adapter may expose that
  evidence as a Context source without transferring corpus or retrieval
  ownership.
- Gateway owns authenticated MCP transport and target enforcement. Context
  supplies exact read-only target metadata but never bypasses Gateway policy.
- Cache owns encrypted/private persistence. Context source caching is
  identity-, authority-, purpose-, destination-, operation-, and source-version
  scoped and is always checked after fresh authorization.

## Governed external sources

Applications declare source policy in their own configuration:

```yaml
context_connectivity:
  enabled: true
  sources:
    aws_documentation:
      source_id: aws_documentation
      provider: aws_mcp
      profile: public_reference
      allowed_purposes: [operator_assistance]
      allowed_destinations: [operator_assistant]
      require_citations: true
      operational_access: false
      no_store: false
      cache_ttl_seconds: 3600
      tool_name: aws-documentation___search_documentation
```

The three credential profiles are `public_reference`, `workload_read`, and
`user_delegated`. Definitions contain no credential or endpoint values.
Consumers bind providers through ports and derive tenant, principal, agent,
workload, job, and authority scope from trusted Identity state.

## Basic use

```python
from agentic_harness.shared.context import (
    AllowAllContextAuthorizer,
    ContextCompilationPlan,
    ContextCompiler,
    ContextDestination,
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    DelegationManifest,
)

plan = ContextCompilationPlan(
    plan_id="support-triage",
    manifest=DelegationManifest(
        manifest_id="support-to-triage",
        destination=ContextDestination(
            component="triage-agent",
            purpose="ticket-triage",
            allowed_slots=("ticket",),
            allowed_fields={"ticket": ("category", "summary")},
        ),
        allowed_source_kinds=frozenset({ContextSourceKind.APPLICATION}),
        require_authorization=False,
    ),
)
fragment = ContextFragment(
    fragment_id="ticket-1",
    source=ContextSourceRef(
        source_id="support-api",
        kind=ContextSourceKind.APPLICATION,
    ),
    slot="ticket",
    content={"category": "technical", "summary": "Production is unavailable"},
    trust=ContextTrustLevel.AUTHENTICATED,
)
view = ContextCompiler(authorizer=AllowAllContextAuthorizer()).compile(
    plan,
    (fragment,),
)
```

`AllowAllContextAuthorizer` is explicit local/test wiring. Production
applications should inject their Identity/Policy adapter.

## Application-owned YAML strategy

AIGP owns strategy validation and tactic execution. The consuming
application owns the selected profile, exact tactic pipeline, version, and
budgets:

```yaml
context_compilation:
  enabled: true
  fail_closed: true
  strategies:
    support_triage:
      version: v2
      profile: structured-state
      tactics:
        - name: deterministic_compaction
        - name: position_aware_rendering
      max_estimated_tokens: 8000
```

Load the section into a consumer config that contains
`dict[str, ContextStrategyConfig]`. Unknown profiles, duplicate tactics, stale
keys, and invalid budgets fail during configuration loading rather than at the
first model call.

Every prompt, model invocation, and agent handoff should then require a
`ContextBoundaryProof`. Construct compiled proof from the resulting
`CompiledContextView` or `CompiledPrompt`. Use `no_dynamic_context` only for a
reviewed boundary such as an opaque object reference; it requires a rationale
and cannot carry compiled-view metadata.

## User-defined tactics

The built-in tactics are deterministic. Consumers can add a model or
domain-specific transform without forking the compiler:

```python
from agentic_harness.shared.context import CallableContextTactic

summarizer = CallableContextTactic(
    "hierarchical_summarization",
    transform=my_summarizer,
    deterministic=False,
    lossy=True,
)
compiler = ContextCompiler(tactics=(summarizer,), authorizer=my_authorizer)
```

The consumer owns model choice, credentials, cost policy, evaluation, and
fallback. The compiler still owns pre-authorization and final limits.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).
