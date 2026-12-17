# Architecture

## Ownership and flow

```text
consumer topology
      │ typed manifest
      ▼
┌───────────────────────────────┐
│ registration/                 │
│ profiles → admission          │
│ publication service           │
└──────────────┬────────────────┘
               │ admitted intent
               ▼
       ports.RegistryControlPort
               │
      ┌────────┴─────────┐
      ▼                  ▼
providers/aws        alternate provider
GA control plane
      │ create/update/submit/status
      ▼
AWS Agent Registry
      │ approved records
      ▼
providers/aws GA data plane ── search / browse / batch-get
      │
      ▼
discovery.RuntimeResolver ──▶ local catalog ──▶ static config
      │
      └── payload-free evidence ──▶ injected host telemetry
```

## Module responsibilities

1. `core/` owns immutable generic records and lifecycle vocabulary.
2. `registration/` owns registration intent, minimum templates, local
   validation, GA descriptor projection, and mutation orchestration.
3. `providers/aws/` owns boto3 clients, AWS errors, polling, pagination, and
   GA control/data-plane operations.
4. `providers/memory/` owns the local catalog implementation.
5. `discovery/` owns deterministic fallback and cache invalidation.
6. `governance/` owns curation use cases but delegates policy decisions.
7. `integrations/` owns safe evidence schemas/hooks, not logging backends.
8. `config.py` owns portable Registry toggles and security settings.

Compatibility facades at package root preserve existing imports while the
physical code follows these ownership boundaries.

## Registration sequence

```text
build typed manifest
  → validate Pydantic/protocol shape
  → apply selected admission profile
  → validate the whole batch before mutation
  → create record or update its existing revision
  → wait until mutable
  → submit draft for approval
  → auto-approval or explicit governance decision
  → discover only approved records
```

`ProtocolMinimumProfile` is reusable. `HarnessProductionProfile` requires owner,
environment, classification, Identity, Contracts, telemetry, audit, health,
and standard tags. Consumers extend this compositionally; the consumer profile
also requires evaluation and a domain tag.

## Discovery sequence

```text
resolve(name/capability)
  → unexpired local cache
  → GA Agent Registry data plane, when enabled
  → local catalog
  → static configuration
  → not found
```

Provider failures are observable and fall back. Invalid registration is
fail-closed before mutation. Cache TTL and `invalidate()` prevent stale topology
from becoming permanent.

## Cross-capability integration

- Contracts supplies canonical API/MCP/tool schemas and safe evidence types.
- Identity owns the canonical target audience, workload, actor-binding, and
  principal/delegation requirement model consumed by Registry.
- Prompt Management validates model-target references for existence, active
  state, artifact resolvability, and target compatibility during admission.
- Policies/Gateway consume those requirements and authorize invocation.
- Health and Evaluation references describe readiness/certification evidence.
- Observability receives target lookup/selection evidence without payloads,
  credentials, raw principals, capability query text, or target ARNs.
- Routing chooses among authorized discoverable candidates; Registry never
  scores or invokes them.

## Certification boundary

Registry's local certification owns manifest/profile validation, lifecycle and
fallback behavior, provider request-shape tests, and its direct Contracts,
Identity-requirement, and Prompt-reference seams. It does not claim Gateway or
Routing behavior merely because their references can be stored in a record.

Provider-live certification creates the smallest cleanup-owned record lifecycle
and proves GA control/data-plane behavior. Authorization and invocation remain
separate consumer-owned integration evidence.
