# Design Principles

## 1. Durable mechanics, Orchestration decisions

Durable owns execution survival and state transitions. Orchestration owns the
business graph and selects the next eligible step. There is one source of truth
for order.

## 2. Current authority before prior evidence

Checkpoints and caches are evidence that work happened, not permission to reveal
or reuse it. Current identity and policy must pass before skip, cache,
checkpoint reuse, resume, and completion.

## 3. At-least-once is the baseline

Runners and side effects are designed for replay. Commands are digest-bound and
idempotent; attempts are per step; checkpoint commits are conditional.

## 4. Leases require fencing

An expired lease can overlap with a slow worker. Every new claim advances a
fencing token, and only the current token may mutate durable state.

## 5. Contracts carry references, not content

Durable history contains stable identifiers, versions, digests, timestamps, and
outcomes. Credentials, claims, PII, prompts, documents, and model/tool output stay
in owning stores.

## 6. Backends implement one semantic model

Local and Temporal are adapters to the same lifecycle and replay contracts.
Backend choice must not change application meaning, authorization order, or
evidence requirements.

## 7. Temporal is optional but production is strict

Importing AIGP has no Temporal/AWS side effects. When the production
profile selects Temporal, validation fails closed on missing mTLS, encryption,
authorization, heartbeat, or Worker Versioning settings.

## 8. Other AIGP packages integrate through ports

Identity/Policy, Orchestration, Caching, Observability, HITL, Memory, Contracts,
Registry, Routing, FinOps, Evaluation, and Health retain their own ownership.
Durable exposes narrow protocols and does not import their implementations.

## 9. Evidence cannot change execution

Evidence emission is content-free and fail-safe. An exporter failure does not
corrupt lifecycle state, while the durable journal still records local
transitions.

## 10. Compatibility is isolated

Established imports are re-exported through explicit compatibility modules.
Legacy sequence handling is not part of the modern coordinator and cannot
silently become the new architecture.
