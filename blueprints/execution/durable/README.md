# agentic-durable

Reusable durable-execution mechanisms for agentic systems. AIGP keeps
executions recoverable and replay-safe without owning an application's business
graph or choosing which business step runs next.

Target (plan EXE-9, OBS-1): Step Functions is the durable backend in both editions, behind this durable port, with Execute retry, cancel and drain; human review runs on the Execute persona. On `main` the Console has Retry and Cancel on Durable workflows and `POST /v1/execute/durable/drain` for AIGP hook-up flows; cancel and drain answer 409 `DURABLE_NOT_AVAILABLE_IN_PROFILE` unless the hardening mode is production. Temporal Cloud and self-run Temporal are roadmap options. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## What it does

- Defines immutable execution, checkpoint, attempt, external-wait, resume,
  cancellation, and compensation contracts.
- Manages execution lifecycle, per-step attempts, checkpoints, suspension,
  cancellation, compensation, expiry, and dead-letter outcomes.
- Provides local claims, expiring leases, and monotonic fencing tokens so stale
  workers cannot commit.
- Enforces idempotent start and lifecycle commands with request-digest binding.
- Calls authority hooks before step execution, completed-result reuse,
  skip/cache reuse, and terminal completion.
- Provides a dependency-free local backend and an optional Temporal backend with
  explicit Workflow ID policies, mTLS, encrypted payloads, worker helpers, and
  tracing propagation.
- Provides a reference-only `ReviewResumeAdapter` that creates a digest-bound
  `ResumeCommand` for a consumer-injected CAS or workflow command port, without
  importing HITL or product schemas.
- Leaves the continuation transport to the consumer: Consumer maps the same
  command to a synchronous, idempotent Temporal Update in production and to
  local checkpoint replay only in its explicit local profile.
- Adapts digest-verified, caller-rehydrated checkpoint state into system-trust
  Context fragments without copying raw output references into model content.
- Preserves established `DurableEngine` and `agentic_harness.execution.durable.temporal` imports
  as compatibility surfaces.

## Preferred composition

```python
from agentic_harness.execution.durable import (
    DurableCoordinator,
    InMemoryDurableStore,
)

coordinator = DurableCoordinator(
    runner=step_runner,             # consumer/runtime adapter
    store=InMemoryDurableStore(),   # replace with a persistent backend in prod
    transitions=orchestration,      # Orchestration owns graph/order
    authority=identity_policy_gate,
    reuse=authorized_cache_adapter,
    evidence_sink=observability_sink,
)

result = await coordinator.run(command)
```

The transition provider is mandatory in the modern API. Durable asks it for the
next valid step; Durable does not calculate business order.

## Package map

```text
agentic_harness.execution.durable/
├── contracts/       immutable, reference-only public commands and outcomes
├── lifecycle/       coordinator, transitions, waits, cancel, compensate, DLQ
├── coordination/    claims, leases, fencing, local concurrency
├── persistence/     backend protocol, journal, conditional/local storage
├── replay/          idempotency, deterministic digests, compatibility/versioning
├── backends/
│   ├── local/       dependency-free local backend
│   └── temporal/    optional client, worker, security, policies, adapters
├── evidence/        content-free events and stable failure classes
├── integrations/    narrow ports, review resume, and Context state adapter
├── profiles/        standalone and fail-closed production composition
├── engine.py        established API compatibility adapter
└── temporal/        established Temporal import compatibility wrappers
```

## Configuration

`BaseDurableConfig` owns backend-neutral settings. `BaseTemporalConfig` owns
Temporal connection, timeout, security, duplicate-ID, and worker-release
settings. `validate_production_config` fails closed unless production uses
Temporal with mTLS, server-name pinning, payload and failure encryption,
authorizer credentials, bounded heartbeat timing, and Worker Versioning
identity.

Temporal and cryptography remain optional dependencies. Importing
`agentic_harness.execution.durable` never connects to Temporal or AWS and does not require the
`temporal` extra.

See [ARCHITECTURE.md](ARCHITECTURE.md), [BOUNDARIES.md](BOUNDARIES.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md). Local and provider-live proof
boundaries are documented in [CERTIFICATION.md](CERTIFICATION.md).
