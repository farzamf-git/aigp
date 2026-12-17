# Architecture

## Configuration ownership

Memory feature settings belong to `agentic_harness.execution.memory.config`
(`BaseMemoryConfig`). Consumer specializes and composes that model in
`src/example_application/configs/settings.py`; `agentic-config` is the common configuration foundation,
not the owner of memory policy.

```text
trusted host identity ──▶ MemoryAccessContext ──▶ MemoryIsolationPolicy
          │                         │                       │
          └──────────────▶ typed MemoryAuthorizationRequest│
                                                           ▼
application curation ──▶ lifecycle/MemoryPublisher ──▶ governance/GovernedMemoryStore
application retrieval ─▶ retrieval/PolicyMemoryRetriever ────────────┤
runtime events ───────────────────────────────────────────────────────┤
                                                                    ▼
                                                         provider-neutral ports
                                                        /                     \
                                                  providers/local      providers/agentcore
                                                                          │
                                             MemoryResourceSpec ──▶ AgentCore control plane

Every operation ──▶ content-free event/span hooks ──▶ host observability
```

## Layers

1. **Contracts** define immutable events, records, filters, queries, typed
   authorization requests, batch outcomes, revisions, and provider boundaries.
2. **Tenancy** validates concrete namespaces and renders hierarchical
   templates from bounded, non-reserved variables.
3. **Governance** enforces authorization before effects and provides an
   identity-provider-neutral tenant/actor/session isolation policy.
4. **Local providers** provide no-op and thread-safe in-memory implementations.
5. **Retrieval** separates provider retrieval from whether results become
   visible to the caller. Shadow mode performs and observes retrieval but
   exposes no memory content.
6. **Lifecycle** coordinates a conditional revision ledger with deterministic
   AgentCore request identifiers, client tokens, an optional provider-neutral
   consistency barrier, and provider deletion before invalidation or
   supersession.
7. **AgentCore data plane** serializes and normalizes events and records while
   translating provider failures to typed errors. Its
   `AgentCoreMemoryConsistency` adapter owns bounded exact-namespace visibility
   and confirmed-absence polling for AgentCore's acknowledged mutations.
8. **AgentCore control plane** serializes first-class resource and strategy
   specifications to the installed boto3 `CreateMemory` request shape.

## Multi-tenant and identity separation

The reusable library never resolves principals or tokens. The host maps its
trusted identity into two deliberately separate views:

```text
raw trusted identity
   ├─ authorization scopes: tenant_scope / actor_scope / session_scope
   │    └─ consumed only by policy and never emitted
   └─ opaque evidence refs: tenant_ref / principal_ref / authority_ref / ...
        └─ emitted to traces, logs, and revision evidence
```

`MemoryIsolationPolicy` can be used without an external IdP. When Cognito,
Entra ID, another OIDC provider, or AgentCore Identity is present, the host
normalizes that identity before constructing the same contract.

## The call stack

Two primary entries wrap an injected provider store: `PolicyMemoryRetriever.retrieve`
(read) and `MemoryPublisher.publish` (write). Retrieval propagates provider
exceptions unchanged. Publication preserves or wraps provider and confirmation
failures as `PublicationError`; earlier ledger and revision failures may
propagate unchanged.

```text
PolicyMemoryRetriever.retrieve(query) -> RetrievalOutcome
├─ [policy.mode is OFF] -> on_event("memory_retrieval", mode="off") -> RetrievalOutcome(OFF)   # terminal
├─ bounded_query = query.model_copy(top_k = min(top_k, max_results))
├─ with self._span("memory.retrieve"): page = self._store.retrieve(bounded_query)   # injected LongTermMemoryStore
├─ filter loop over page.records:                        # min_score / max_age / required_metadata / char budget
│     └─ collect up to max_results into visible
├─ self._on_event("memory_retrieval", provider_result_count, filtered_result_count)
└─ RetrievalOutcome(records = tuple(visible) if ADVISORY else (), ...)   # SHADOW executes but returns no records

MemoryPublisher.publish(logical_id, version, draft) -> MemoryRevision
├─ prepared = draft.model_copy(request_identifier = publication_request_identifier(...))
├─ revision = self._ledger.get(logical_id, version)      # injected RevisionLedger
│     ├─ [None] -> MemoryRevision(PENDING); self._ledger.put(revision)   # RevisionConflictError -> re-get
│     └─ [draft differs] -> raise RevisionConflictError                  # terminal
├─ [status CONFIRMED] -> return revision                 # idempotent replay, terminal
├─ [status SUPERSEDED | INVALIDATED] -> raise PublicationError           # terminal
├─ self._ledger.transition(expected={PENDING,FAILED,PUBLISHING}, status=PUBLISHING)
├─ try:
│  ├─ with self._span("memory.publish"): result = self._store.create_records((prepared,), client_token)
│  ├─ [result.failed or not successful] -> raise PublicationError
│  ├─ consistency.wait_visible(provider_record_id, exact namespace)
│  │    └─ [not confirmed] -> raise PublicationError
│  ├─ self._ledger.transition(expected={PUBLISHING}, status=CONFIRMED, provider_record_id)
│  └─ on_event(status="confirmed") -> return confirmed    # terminal success
└─ except Exception:
   ├─ self._ledger.transition(expected={PUBLISHING}, status=FAILED, failure_reason)   # RevisionConflictError swallowed
   ├─ on_event(status="failed")
   └─ raise (PublicationError as-is, else wrap "memory publication failed" from error)   # terminal
```

`MemoryPublisher.invalidate` and `.supersede` first delete the provider record,
confirm stable exact-ID absence through the injected consistency barrier, and
only then transition the ledger. A provider deletion or confirmation failure
leaves the revision confirmed rather than creating a false lifecycle state.
`AgentCoreMemoryConsistency.delete_and_confirm_absent` first applies its
policy-owned bounded delete-attempt budget. It retries typed throttling,
service, retryable provider, and immediate post-publication
`ValidationException`/`BadRequestException` failures. Authorization failures,
invalid-input failures, and validation failures outside the exact delete
operation propagate immediately. Absence polling begins only after a delete
attempt succeeds.
AgentCore's exact record lookup is the default deletion authority because
`ListMemoryRecords` can retain a tombstoned summary after the delete is
acknowledged and `GetMemoryRecord` is already absent. Consumers that must
immediately reuse or externally enumerate a namespace can set
`require_list_absence=True`; that stricter mode deliberately waits for both
views and may take substantially longer.
Deletion uses the resource-scoped provider record identifier after authorization
has evaluated the revision namespace. This avoids coupling lifecycle correctness
to provider revisions that reject otherwise-valid trailing-slash namespaces.

The consistency contract is provider-neutral:

```text
MemoryPublisher ──▶ MemoryConsistencyBarrier
                         │
                         └── providers/agentcore/AgentCoreMemoryConsistency
                               ├── wait_visible
                               └── delete_and_confirm_absent
```

Other providers may supply their own barrier or omit it only when their mutation
contract is synchronously visible and absent. Provider-specific polling and
error interpretation remain outside lifecycle policy. `MemoryPublisher` invokes
the barrier once; it does not wrap a provider-owned consistency barrier with a
second retry loop.

## AgentCore strategy model

The resource layer models every current strategy family:

- Semantic facts and knowledge.
- Continuously consolidated summaries.
- User-preference memory.
- Episodic memory with an optional reflection namespace/schema.
- Episodic reflection namespaces are validated as the same namespace or a
  hierarchical parent of the episode namespace, matching the AgentCore
  control-plane contract before any deployment call.
- Custom semantic, summary, user-preference, episodic, or self-managed
  extraction.

Record metadata schemas, indexed keys, namespace variables, KMS keys, execution
roles, event expiry, tags, and Kinesis stream delivery are part of the same
declarative resource.

## Failure behavior

Core models fail closed on invalid configuration. AgentCore operations raise
typed provider errors and never silently discard a failed write. Advisory
fail-soft behavior belongs in the host composition layer, where the application
can decide which reads may degrade and which publication/audit failures must
block.

## Observability

Adapters accept optional event and span hooks. Hook fields contain operation,
status, duration, retryability, mode, counts, and host-created opaque evidence
references; they do not contain event payloads, record content, search queries,
actor IDs, session IDs, namespaces, or authorization scope values.

The state certificate separately proves the full content-free evidence chain:
Identity authorization, `memory.read`/`memory.write`, provider operation,
revision transition, and FinOps usage all retain one opaque journey reference.
Provider-backed list and semantic retrieval checks use bounded eventual-
consistency polling; authorization ordering and injected-failure behavior remain
deterministic local checks.
