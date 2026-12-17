# Architecture

Context compilation is a two-stage boundary: security/correctness always runs
before relevance/efficiency.

```text
public reference · enterprise search · RAG · MCP/API source
                              │
        Identity/Policy → Context Source Service ← Gateway/provider
                              │
      authorize → budget → authorized cache → query → validate/evidence
                              │ typed, cited ContextSourceBatch
                              ▼
request · conversation · memory · tool · durable · HITL · application
                              │
                   source-owned adapters
                              │ typed ContextFragment
                              ▼
┌──────────────────────────────────────────────────────────────────┐
│ Context Compiler                                                 │
│                                                                  │
│  1. Security and correctness                                     │
│     source/slot allowlists → trust → lifetime → sensitivity      │
│     → content scan → Identity/Policy authorization               │
│     → dedup/supersession → field projection                      │
│                                                                  │
│  2. Relevance and efficiency                                     │
│     rolling window · compaction · ranking · offloading           │
│     · position-aware rendering · injected custom tactics         │
│                                                                  │
│  3. Final destination byte/token/fragment validation             │
└──────────────────────────────┬───────────────────────────────────┘
                               │ CompiledContextView
             ┌─────────────────┼───────────────────┐
             ▼                 ▼                   ▼
       Prompt assembly    agent handoff      evaluation/evidence
       static prefix +    typed scoped       context quality and
       dynamic slots      payload            decision trace
```

## Ownership

- Contracts owns shared schema primitives and safe evidence references.
- Context owns fragment, destination, plan, tactic, compiler, and evidence
  contracts.
- Identity and Policies authorize access; context never validates credentials
  or replaces Gateway enforcement.
- Source capabilities own retrieval and convert results to `ContextFragment`.
- Context Source Service owns provider-neutral acquisition ordering and source
  release contracts, not provider clients, corpora, credentials, or endpoints.
- Prompt owns final prompt assembly and complete-prompt quality checks.
- Cache may store an authorized compiled view, but authorization runs before
  lookup and before serve.
- Observability exports content-free compiler evidence.
- Evaluation tests context selection, omission, compression, and final outcome.

## Dependency direction

```text
Contracts + Config
        ▲
        │
     Context
        │ structural ports and evidence only
        ├──▶ Prompt assembly
        ├──▶ Memory / Durable / Registry / HITL source adapters
        ├──▶ Identity / Policy authorization adapter
        ├──▶ Cache adapter
        └──▶ Observability / Evaluation adapters
```

Context core does not import AWS, AgentCore, an application, or a model SDK.
Provider and application adapters point inward to Context-owned ports.

## Source acquisition boundary

`ContextSourceQuery` carries caller intent only. Tenant filters, principal
scope, group membership, workload/job identity, authority revision, and policy
session references are derived into `TrustedContextScope`; callers cannot
submit them. `ContextSourceService` then enforces this order:

```text
definition/request validation
  → Identity/Policy authorization
  → authorization-aware cache lookup
  → FinOps/capacity reservation on cache miss
  → provider invocation
  → authority/version/result/citation/sensitivity/guardrail validation
  → authorized cache write
  → content-free evidence
  → ContextFragment(instruction_authority=data)
  → destination-specific compilation
```

Public reference sources cannot gain operational access. User-delegated
sources require a principal. Cache hits are never authorization hits.

## Always-on boundary proof

Compilation is enforced at the receiving API rather than assumed from call
ordering. Prompt, inference, and A2A adapters accept a `ContextBoundaryProof`
and reject a missing proof, a proof replayed for another boundary, or a
context-free declaration without a reviewed rationale. This keeps the compiler
provider-neutral while allowing consumer CI to statically reject newly added
calls that omit the proof keyword.

Applications declare profile/tactic/version/budget selections in their own
configuration. `ContextStrategyConfig` validates that declaration; Context
still owns tactic implementations and final limit enforcement.

## Prompt path

```text
PromptResolver → immutable PromptArtifact (stable instructions)
ContextCompiler → CompiledContextView (authorized dynamic state)
compile_runtime_prompt → CompiledPrompt
    ├── cacheable_prefix = static PromptArtifact text
    └── dynamic_context = compiled slots
Inference → provider-specific request
```

This split keeps provider prompt caching stable and prevents user/identity
context from entering a shared cache prefix.
