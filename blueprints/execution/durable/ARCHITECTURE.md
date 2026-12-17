# Architecture

## Ownership model

```text
Orchestration                         Durable
─────────────                         ───────
graph and plan version     ────────▶  stable execution identity
eligible/next transition   ────────▶  attempts, claims, leases, fencing
loop and terminal rules    ────────▶  checkpoints and execution journal
verification requirements ────────▶  wait/resume/cancel/compensate
                                      replay and backend compatibility
```

Durable consumes `TransitionProvider.next_step(execution_id, completed_steps)`.
It never owns the business sequence. `SequenceTransitionProvider` exists only
inside `replay.compatibility` for established consumers of
`DurableEngine(..., steps)`.

## Runtime flow

```text
DurableExecutionCommand
          │
          ▼
Authority.before_start
          │
          ▼
Backend.start (idempotency key + request digest)
          │
          ▼
Reload completed checkpoints
          │
          ├──▶ Authority.before_reuse(COMPLETED)
          │
          ▼
Orchestration TransitionProvider ──▶ selected step or terminal
          │
          ▼
Authority.before_step
          │
          ▼
Local claim + lease + fencing token
          │
          ▼
Authorized skip/cache evaluation
          ├── reuse ─▶ Authority.before_reuse(SKIP/CACHE)
          └── execute ▶ injected DurableStepRunner
          │
          ▼
Conditional checkpoint with fencing token
          │
          ├── failure ─▶ per-step attempt ─▶ retry or dead-letter
          └── success ─▶ ask Orchestration again
          │
          ▼
Authority.before_completion ─▶ terminal commit
```

Authority is deliberately checked before reuse. A checkpoint, skip, or warm
cache entry proves prior work, not current authorization.

External review continuation follows the same rule:

```text
review resolution references
        │
        ▼
ReviewResumeAdapter ──▶ digest-bound ResumeCommand
        │
        ▼
consumer command port ──▶ CAS durable state or signal/update workflow
        │
        ▼
revalidate current delegated authority ──▶ resume selected checkpoints
```

The adapter never calls an application worker directly. The consumer owns the
persistent CAS or workflow transport and may use a downscoped delegated
authority without rewriting the original application authority.

Consumer's production adapter uses a Temporal Update rather than an
out-of-band replay. The Workflow validator binds the update to the current
execution and journey while it is in `awaiting_review`; the handler waits until
output and quality finish, so acknowledgement means the authoritative workflow
history contains the resumed work. Before closing, the workflow waits for its
accepted Update handler to finish so the client cannot lose the completion
result. The in-process adapter remains independent of Temporal and is selected
explicitly for local tests.

Target (plan EXE-9, OBS-1): Step Functions is the durable backend in both editions, behind this durable port, with Execute retry, cancel and drain; human review runs on the Execute persona. On `main` the Console has Retry and Cancel on Durable workflows and `POST /v1/execute/durable/drain` for AIGP hook-up flows; cancel and drain answer 409 `DURABLE_NOT_AVAILABLE_IN_PROFILE` unless the hardening mode is production. Temporal Cloud and self-run Temporal are roadmap options. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## Local backend

`InMemoryDurableStore` is the reference implementation of `DurableStateStore`.
It provides:

- digest-bound idempotency receipts for start, suspend, resume, cancel, and
  compensation;
- attempt counters keyed by `(execution_id, step_id)`;
- one active claim per step;
- expiring leases;
- monotonically increasing fencing tokens after every acquisition;
- checkpoint commits that require the current token and an unexpired claim; and
- an append-only, content-free execution journal.

It is for local tests and conformance. A persistent adapter must preserve the
same atomic/conditional semantics.

## Temporal backend

The canonical optional implementation is under `backends/temporal/`:

- `client.py` starts Workflows with explicit conflict and closed-ID reuse
  policies.
- `security.py` builds pinned mTLS and AES-256-GCM payload encryption from secret
  references.
- `connection.py` assembles secure client options and optional OTEL
  interceptors.
- `activities.py` defines schedule-to-close, start-to-close, heartbeat, retry,
  and non-retryable policy.
- `worker.py` provides parameterized worker and lifecycle-probe helpers.
- `versioning.py` requires stable deployment and immutable build IDs.
- `messaging.py` allow-lists correlation-only memo fields.
- `workflow.py` exposes a deterministic scheduling protocol rather than
  application Workflow code.

The historical `agentic_harness.execution.durable.temporal.*` modules re-export these canonical
implementations. `temporalio` and `cryptography` are imported lazily.

AgentCore native asynchronous-task tracking is not a Durable backend. Temporal
may invoke a Runtime step whose process registers a native task, but only
Temporal owns attempts, timers, retries, checkpoints, waits, resume,
cancellation, compensation, and replay history.

Consumer deploys the Temporal worker with a distinct ECS task role. Its
AgentCore Runtime data-plane statement grants only
`bedrock-agentcore:InvokeAgentRuntime` and
`bedrock-agentcore:StopRuntimeSession` against the exact configured supervisor
Runtime ARN. The first action executes a durable step; the second is used only
to stop that Runtime session after timeout or cancellation. Cancellation uses a
deterministic AgentCore-compatible idempotency token and bounded retries only
for retryable conflict or throttling responses; a terminal cleanup failure is
logged without replacing Temporal's cancellation outcome. Runtime session IDs
preserve the readable agent/journey form when it satisfies AgentCore's
33–256-character contract, and otherwise use a bounded safe prefix plus a
deterministic digest. The full runtime topology JSON remains application
configuration and is not used as an IAM wildcard.

The default `governed_coordinator` capability profile also limits persistence
to the exact Application, HITL review, RunAuthority, audit-outbox, FinOps, and
health resources needed to load a governed command, authorize and attest it,
reserve the Runtime invocation, and commit review completion or expiry. Direct
Bedrock inference, AgentCore Gateway invocation, Registry discovery, AgentCore
Memory access, project-wide DynamoDB wildcards, and consumer document-bucket
access are absent from this production profile.

`legacy_full_pipeline` is an explicit compatibility profile for replaying the
historical workflow whose phase activities ran the consumer pipeline inside the
Temporal worker. Those permissions are conditionally materialized only for
that profile; the live deployment and resume operators always request
`governed_coordinator`. The one-shot in-VPC certification starter reuses the
role only for exact Application/RunAuthority submission operations and has no
direct model, Gateway, Registry, Memory, or document-bucket permission.

## Contract and payload policy

Durable contracts carry opaque references, versions, digests, counters, and
timestamps. They do not carry credentials, raw claims, PDFs, prompts, model
content, tool content, reviewer comments, or memory content. Owning stores retain
those values; Durable records only references needed for replay and evidence.

## Profiles

- `StandaloneProfile` permits a local authority adapter but still requires an
  externally supplied transition provider.
- `ProductionProfile` requires Orchestration, a real authority adapter, an
  evidence sink, and secure Temporal configuration. Validation rejects local
  backend use, plaintext transport, missing codec/failure encryption, missing
  authorizer secret, invalid heartbeat timing, or absent Worker Versioning
  identity.
