# Boundaries

## Durable owns

- Stable execution identity and backend-neutral status.
- Idempotent start, suspend, resume, cancel, and compensation command semantics.
- Execution journal and checkpoint commit semantics.
- Attempts scoped to an exact execution step.
- Local claims, leases, fencing tokens, and stale-worker rejection.
- Generic external waits, continuations, cancellation, compensation, expiry,
  failure classification, and dead-letter.
- Reference-only review continuation adaptation; HITL owns the review result
  and the consumer owns the resumed business operation.
- Replay digests, plan compatibility, and worker-release compatibility.
- Backend protocol plus local and optional Temporal adapters.
- Content-free durable evidence.

## Durable does not own

- Business graph, phase order, transition eligibility, loop policy, terminal
  policy, or maker-checker requirements: Orchestration owns these.
- Human-review records, reviewer authorization, review APIs, SSE, or decisions:
  HITL owns these. Durable stores only an `external_ref` and resolution reference.
- User or agent memory: Memory owns content and retrieval.
- Authentication, identity issuance, OBO credentials, or policy vocabulary:
  Identity and Policy own these. Durable invokes an `AuthorityGate`.
- Cache authorization or cache contents: Caching owns these. Durable only
  evaluates a `ReuseProvider` after current authority passes.
- Target registration, routing decisions, prompt composition, contract
  validation, cost policy, exporters, or application business records.
- Temporal service infrastructure, database, networking, backup, or upgrades.

## Dependencies

Required:

- `agentic-config` for reusable configuration and secret resolution.
- `agentic-observability` for canonical journey/evidence value types.
- Python standard library.

Optional:

- `temporalio` and `cryptography` through the `temporal` extra.

Forbidden:

- Application, Consumer, runtime, deployment, infrastructure, or tool packages.
- Direct imports of Orchestration, Identity, Policy, Caching, HITL, Memory,
  Registry, Routing, FinOps, or Evaluation implementations.

Those capabilities connect through protocols in `integrations/`.

## Consumer responsibilities

A consumer supplies:

- an Orchestration-owned `TransitionProvider`;
- a step runner that performs one exact step;
- a production persistence/backend adapter when local memory is insufficient;
- an authority adapter that reloads current identity/policy state;
- optional authorized cache/skip reuse;
- an observability evidence sink; and
- application-specific adapters for HITL, Memory, Registry, Routing, and other
  AIGP packages without importing them into Durable.

Compatibility imports remain available, but new code should use
`DurableCoordinator` and ownership-based packages.
