# Best Practices

## Data lifecycle

- Keep raw short-term events for the minimum useful period.
- Skip automatic extraction for sensitive workflows unless a reviewed use case
  explicitly requires it.
- Publish long-term records only after application-owned curation and approval.
- Delete or invalidate long-term records explicitly; event expiry is not a
  substitute for long-term deletion.
- Record provenance and policy/configuration versions as metadata, never raw
  credentials or unrestricted application state.

## Isolation and authorization

- Use hierarchical namespaces containing tenant and actor scopes.
- For AgentCore-managed extraction, include `{actorId}` or `{sessionId}` in
  strategy namespaces; never extract all tenants into one static namespace.
- For episodic strategies, make the reflection namespace equal to or a
  hierarchical parent of the episodic namespace; sibling namespaces are
  rejected by AgentCore.
- Declare every template variable with a `NamespaceKeySpec`.
- Enforce namespace-scoped IAM in the host/deployment layer.
- Use opaque or pseudonymous actor identifiers and avoid direct PII in namespace
  segments.
- Never use wildcard namespaces for writes.
- Keep authorization scopes separate from telemetry references; scope values
  must never be logged.
- Reject batches spanning namespaces and authorize one exact namespace before
  the provider effect.
- Treat explicitly approved shared prefixes as exceptions, never as an
  implicit cross-tenant namespace.

## Retrieval

- Start in shadow mode and measure result quality before exposing advisory
  memory.
- Require approval/provenance metadata where appropriate.
- Bound top-K, minimum score, age, and total characters.
- Treat every retrieved record as untrusted advisory context, not authoritative
  application state or executable instructions.
- Render records into prompts only after application-owned sanitization and
  trust labeling.
- Use `memory_records_to_context_fragments` only after Memory tenant isolation,
  retrieval authorization, policy filtering, and revision selection. Context
  Compilation must independently authorize the exact destination before render.

## Publication

- Use a durable revision ledger for production publication.
- Keep `(logical_id, version)` immutable.
- Retry with the same request identifier and client token.
- Treat a provider acknowledgement as acceptance, not visibility. Inject the
  provider's `MemoryConsistencyBarrier` and require exact-namespace visibility
  before transitioning a revision to `CONFIRMED`.
- Mark old revisions superseded only after the replacement is confirmed.
- Delete provider records before marking revisions superseded or invalidated;
  require stable exact-ID absence, and retain the prior ledger state when
  deletion or confirmation fails.
- Treat AgentCore `GetMemoryRecord` as the default deletion authority after a
  successful delete. Its namespace list can retain a tombstoned summary after
  exact lookup is already absent. Enable `require_list_absence` only when the
  consumer must immediately reuse or externally enumerate that namespace.
- Pass the exact persisted namespace when deleting an AgentCore Memory record;
  record identifiers alone do not express the tenant/actor isolation boundary.
- Treat bounded AgentCore `ValidationException`/`BadRequestException`
  responses during immediate post-publication deletion as eventual-consistency
  signals. Retry the exact record ID and persisted namespace; never advance
  the revision ledger until deletion is acknowledged.
- Bound delete attempts separately from absence polling in
  `MemoryConsistencyPolicy`. Retry typed throttling, retryable service failures,
  and delete-operation consistency validation only. Propagate authorization,
  invalid-input, and unrelated validation failures immediately.
- Require several consecutive authoritative exact-read absence observations
  before advancing the revision ledger. If a just-deleted record reappears
  during that stability window, reassert the exact namespace-scoped delete
  within the existing bounded deletion budget.
- When a workflow can supersede or invalidate immediately after publication,
  use `AgentCoreMemoryConsistency` for AgentCore or another provider-owned
  barrier. This prevents a delete acknowledgement from racing ahead of an
  acknowledged batch create that has not yet materialized.
- Keep consistency mechanics in the provider adapter and lifecycle decisions in
  `MemoryPublisher`; applications configure the bounded policy, and the
  publisher invokes the barrier once rather than adding another retry loop.
- Surface failed or conflicting writes; do not hide them behind blanket
  fail-soft exception handling.

## AWS integration

- Inject and reuse clients, or use `agentic-aws` with an explicit
  `AwsEnvironment`; reserve ambient boto3 construction for compatibility.
- Configure adaptive retries, bounded timeouts, and user-agent attribution in
  the host's boto3 client factory.
- Encrypt memory resources with a customer-managed KMS key when compliance or
  separation requirements justify it.
- For CloudFormation-managed durable memories, prefer
  `DeletionPolicy: RetainExceptOnCreate` with
  `UpdateReplacePolicy: Retain`: established memory survives normal stack
  removal or replacement, while a failed initial deployment does not leave
  name-conflicting orphan resources.
- Use an execution role for Kinesis delivery and self-managed extraction; never
  static credentials.
- Validate serialized requests against the botocore service model used in the
  deployed environment.

## Observability

- Wire the hooks to the shared observability library.
- Record operation, outcome, duration, mode, counts, and typed error class.
- Do not emit content, queries, actor/session identifiers, namespaces, or
  metadata values in logs, metrics, or span attributes.
- Avoid high-cardinality identifiers as metric dimensions.
