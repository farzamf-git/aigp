# agentic-hitl

Framework-neutral human-review lifecycle components for consequential agentic
workflows. Applications can adopt the contracts, lifecycle, decision planning,
queueing, streaming, or ports independently, or compose the complete package.

## What it does

- Defines generic subject/workflow/payload review tasks, reviewer votes,
  quorum thresholds, queues, leases, terminal states, ordered events, and
  stable errors.
- Plans atomic compare-and-swap transitions, one-vote-per-reviewer enforcement,
  payload/deadline binding, and idempotent votes without choosing a database
  or workflow engine.
- Provides safe queue normalization and short reconnecting SSE framing with
  `Last-Event-ID` resume and authorization on every connection.
- Exposes repository and workflow-continuation ports plus optional,
  content-free lifecycle evidence. The repository port includes complete
  structural release/expiry outbox records and claim, lease, reconciliation,
  submission, and completion operations without importing a host data model.
- Defines the adoption requirement for one consumer-owned, account/Region
  API Gateway logging role. Individual review APIs consume that central
  prerequisite and never compete to own API Gateway account settings.
- Contributes a portable HITL API image requirement with a generic ADOT-layer
  preparation reference. The adopting application maps that reference to its
  selected AWS-managed layer and preparation implementation.
- Keeps authorization, telemetry implementation, durability, configuration
  loading, discovery, networking, and business policy in their owning capabilities.
- Provides separate Context adapters for bounded review state and an
  already-authorized, version-checked payload. Review state never dereferences
  `payload_ref`.

## Ownership-based modules

```text
agentic_harness.governance.hitl/
├── contracts/    portable review schemas and opaque-reference fields
├── lifecycle/    pure request/claim/release/resolve/expire/cancel rules
├── decisions/    atomic commit plans, event sequencing, idempotency
├── queueing/     authorized queue filters, bounds, deterministic order
├── streaming/    SSE cursors, frames, heartbeats, reconnect bounds
├── ports/        repository and durable-workflow continuation interfaces
├── integrations/ provider images plus review-state/payload Context adapters
└── telemetry/    optional privacy-safe evidence projection
```

Legacy module paths (`models`, `state`, `errors`, `protocols`, `evidence`) are
thin compatibility exports. New consumers should import the ownership module
they need or use the stable package-level API.

## AWS provider profiles

> **Target (plan EXE-9):** the platform's durable actions run on a Step Functions backend. Temporal Cloud and self-run Temporal both stay on the roadmap, so the Temporal adapter below is a consumer option today. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

The core stays provider-neutral. Consumers may bind the same review lifecycle
to Temporal Updates, Step Functions Standard callback tasks, or an AgentCore
Harness inline function. AgentCore Harness `toolUseId` is only a correlation
handle: the caller must persist the review and later construct the tool result
from the authoritative decision ledger. The Step Functions `InvokeHarness`
integration is request/response only, so it is not the human-wait state.
Verified Permissions remains Identity-owned, and an AgentCore Dogwood temporal
policy may require a fresh correlated approval before a later Gateway tool call
without becoming the approval ledger.

## Configuration ownership

The Config capability owns `BaseHitlConfig`; Consumer subclasses and composes it
in `src/example_application/configs/settings.py`. `agentic_harness.governance.hitl.config` remains only as a compatibility
export for existing consumers and contains no second settings definition.

Consumer adoption lives in `src/example_application/app/reviews/`: a boundary mapper converts Consumer
fields and pre-generic persisted names into generic references, a review-only
ASGI app exposes only review routes, and a DynamoDB adapter binds the contracts
to the four-level Identity capability, API Gateway streaming, Observability, and a
Durable-owned `ReviewResumeAdapter`. Reusable HITL contracts contain no Consumer
field aliases. Identity performs resource-aware Cedar authorization and
supplies purpose-separated opaque reviewer references. Assignment and
separation-of-duties checks remain local controls with separately labelled
evidence; HITL never interprets tokens, roles, Cedar, or consumer data.
Live state certification creates a run-scoped task, proves unauthorized denial,
performs authorized atomic voting, verifies quorum/idempotent replay and conflict
handling, checks ordered SSE delivery, and removes its temporary records.

## Core flow

1. Create an idempotent `ReviewTask` with opaque subject/workflow/payload references.
2. An authenticated human claims a bounded lease.
3. The host records a resource-aware policy decision separately from local
   assignment, step-up, and separation-of-duties controls.
4. Submit a `DecisionCommand` with expected versions and idempotency key.
5. The repository atomically commits one immutable reviewer vote, task/event
   state, idempotency, audit, and either a host-subject update or a subject
   payload-version `ConditionCheck`. Business state and a release intent are
   added only when the terminal approval/denial threshold is reached. AWS
   adapters freeze the exact transaction request in a conditional attempt
   envelope before submission so concurrent retries reuse byte-equivalent
   `TransactItems` and authorization evidence.
6. Consumers reconnect below the adopting transport's configured timeout and
   authentication-age boundary, then resume ordered, strongly consistent
   primary-key event reads using `Last-Event-ID`. Consumer uses a 50-second
   segment under its 55-second API Gateway response-streaming timeout.
7. Terminal release sends a digest-bound `ResumeCommand` through Durable; the
   consumer CAS-reopens the required checkpoints before any external effect.
   Consumer's production adapter starts an idempotent Temporal Update and waits
   only for the `ACCEPTED` stage. The authoritative workflow performs
   output/quality and a terminal activity completes the release outbox/status.
   Consumer's application-owned release authority uses actor-scoped grants:
   the release worker can publish only the approved-precedent namespace and
   separately authorize only the exact journey's `workflow:resume`; the
   Temporal worker can authorize only output/quality phases; and the supervisor
   can perform only those phases, the quality Agent/Runtime hop, its exact
   authority-scoped quality memory actor, and the declared Gateway/LOS access.
   Every permission is an explicit action/resource pair.
8. A scheduled host adapter queries due tasks, atomically expires one task by
   version, and sends a mutually exclusive expiry Update. The waiting workflow
   compensates without inventing a human decision.
9. Business review context remains behind `payload_ref`. Consumer exposes a
   separately authorized, whitelist-only projection built from classifications,
   policy identifiers, and schema field names; raw summaries and judgment text
   never enter reusable HITL contracts or reviewer responses.
10. Immediately before a consequential side effect, the adopting workflow
    revalidates the decision reference, authority, payload/resource version and
    policy session. Delivery through SSE, queues, traces, or a model tool result
    never substitutes for that check.

Legacy persistence migration is application-owned. The reusable contract never
fabricates quorum votes; Consumer may attest a pre-quorum-schema terminal record
only at its adapter boundary and marks it with an explicit migration policy
version.

## Lifecycle evidence

`HitlEvidence` publishes `hitl.requested`, `hitl.claimed`, `hitl.decided`, and
`hitl.released` through an optional `agentic_harness.shared.contracts.TelemetrySink`.
`request()`, `claim()`, `resolve()`, and `release()` accept caller-supplied
opaque `SafeReference` values for journey, review, principal, and authority
correlation. Reviewer keys, task IDs, tenant IDs, payload references, and
rationales are not copied into evidence attributes. Authorization still runs
before every transition, and evidence failure cannot change durable review
state.

See [ARCHITECTURE.md](ARCHITECTURE.md), [BEST_PRACTICES.md](BEST_PRACTICES.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md), and [BOUNDARIES.md](BOUNDARIES.md).

## Certification

The data-only manifest registers pure lifecycle, architecture, contract, and
consumed-port probes. HITL owns proof that it calls Config, Contracts evidence,
trusted Identity context, resource authorization, content-free telemetry, and
durable resume ports. Transports, repositories, workflow engines, and business
decisions remain consumer certifications.

`HitlCertificationEvidence` makes the live claim explicit:

- `focused_boundary` may use synthetic prerequisites to prove the review API,
  authorization denial, atomic decision, SSE, and durable-release boundary. It
  must not claim that the application journey ran.
- `full_application_journey` requires real application prerequisites and
  one typed causal envelope that binds the application, workflow, journey,
  review subject, review workflow, and decision. It must prove real input,
  review creation, authorization, atomic decision, durable release, and
  downstream terminal completion.

The evidence model rejects a full-journey claim backed by synthetic
prerequisites, missing causal references, cross-application/cross-workflow
review bindings, or incomplete lifecycle proof. Separate successful probes
cannot be joined after the fact to manufacture a full-journey claim.
