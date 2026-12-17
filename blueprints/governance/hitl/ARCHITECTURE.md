# Architecture

## Configuration ownership

Human-review feature settings are owned by the Config capability as
`agentic_harness.shared.config.BaseHitlConfig`. Consumer specializes and composes that model
in `src/example_application/configs/settings.py`; `agentic_harness.governance.hitl.config` is a compatibility export only.
Configuration does not own review policy or lifecycle semantics.

`agentic-hitl` is a hexagonal, ownership-based domain package. A consumer may
use only contracts and lifecycle rules, add queueing/streaming, or bind the full
set to its persistence and workflow adapters.

The package also contributes `HITL_API_IMAGE`, a portable
`DeployableImageRequirement`. Its preparation reference states the generic
need for an ADOT layer; it does not name a Consumer hook, AWS account, Region,
layer ARN, or deployment function. Consumer resolves that reference in its CI
composition layer.

![HITL ownership and Consumer adoption](architecture.svg)

```text
Identity/Policies ─authorize─┐
Contracts ─generic schemas─┤
Config ─deployment bounds──┤
                            v
Review-only ASGI ──> HITL contracts/lifecycle/decisions ──> Consumer repository
     │                   │                                  │
     │                   ├── queueing / short SSE projection ├── DynamoDB vote transaction
     │                   └── workflow continuation port      └── quorum release outbox
     │
     ├── Observability records bounded evidence
     └── Gateway/API Gateway owns authenticated network boundary

Durable/Temporal/Step Functions owns waiting, retry, callback tokens and resume.
Its structural `ReviewResumeAdapter` consumes the HITL reference-only request
without importing HITL. Consumer injects a command port that CASes its durable
checkpoints and dispatches through the selected Durable backend; it does not
replay a Supervisor method. When Temporal is configured, the release outbox
worker sends one idempotent Workflow Update carrying only review, resolution,
journey, and delegated-authority references. The caller waits only for Temporal
Update `ACCEPTED`; the workflow owns output/quality and invokes a terminal
Consumer activity that verifies artifacts, completes delegated authority, and
atomically marks the release outbox complete. A scheduled expiry adapter uses a
due-time GSI and the same task-version CAS. Decision and expiry Updates are
mutually exclusive. Accepted expiry intents remain in the reconciliation index
until aggregate compensation is durably persisted and the intent reaches
`COMPLETED`.

The reusable HITL package does not define Consumer runtime targets. Consumer's
identity adapter issues a versioned, application-owned release authority with
one `ActorScopedGrant` per execution hop:

| Actor | Allowed scope |
|---|---|
| release worker / `exception_handler` | `memory:write` only to the exact approved-precedent `MemoryNamespace` |
| release worker / `hitl-release-worker` | `workflow:resume` only for the reviewed journey; this is authorized before checkpoint/idempotency mutation and the Temporal Update |
| Temporal worker | `phase:output` and `phase:quality` only on the reviewed `Application` |
| supervisor Runtime | output/quality phases, quality Agent/AgentRuntime delegation, the authority-scoped quality `MemoryActor`, and declared Gateway/LOS tool access |

Each grant contains explicit action/resource pairs, not independent lists whose
Cartesian product could create unintended permissions. The live certifier
checks the exact grant set and explicit cross-actor/cross-pair denial probes.
AgentCore OBO does not broaden this scope, and Gateway policy remains a separate
enforcement plane.

The memory adapter authorizes the namespace write before calling AgentCore.
Its subsequent exact-record visibility check is an internal postcondition of
that same publication, performed directly against the provider adapter; it does
not expose general memory reads or require `memory:read` in the delegated
release authority.

The reusable task retains only `payload_ref`. The Consumer API separately
authorizes `review:context`, loads the application, and derives a whitelist-only
projection from policy identifiers, classifications, and safe schema field
names. Raw summaries, judgment text, PII values, and source-document content
are excluded.
```

The commit boundary is one adapter-owned transaction:

`task CAS + decision evidence + activity event + audit/outbox + business state + release outbox`

Workflow engines consume the result through `ReviewResumePort`. A Temporal
signal/update or an AWS Step Functions Standard `.waitForTaskToken` adapter can
implement that port without changing review semantics. Step Functions callback
tokens remain Durable-owned secrets and are never review IDs or SSE payloads.
An AgentCore Harness inline function may be another request/result transport:
the invoking client persists the review before returning and later maps the
authoritative ledger result back to the same `toolUseId`. The optimized Step
Functions `InvokeHarness` integration cannot own this wait because it does not
support `.waitForTaskToken` and does not preserve raw inline tool-use blocks in
its transformed output.

If a later side effect traverses AgentCore Gateway, the Policies capability may
apply a Dogwood temporal rule that requires a correlated, fresh approval in the
same policy session. That native rule is a final enforcement boundary only.
The HITL transaction remains the source of truth, and Policy-session rotation
after a policy update must not invalidate or rewrite the stored decision.

SSE is a projection of durable ordered `ReviewEvent` records. The DynamoDB
adapter reads deterministic primary keys strongly consistently and stops at the
first missing sequence. Connections deliberately close below the adopting
transport's configured timeout and authentication-age boundary, ask the client
to reconnect, and resume through `Last-Event-ID` after fresh authentication and
resource-aware authorization. Missing, cross-tenant, and otherwise inaccessible
review IDs share one external response and stream error code; internal
authorization/observability evidence retains the distinct reason with an opaque
review reference.

For Consumer's Cognito reviewer profile, the pre-token-generation Lambda can be
invoked only by the deployed reviewer user pool in the current account. Its
resource policy retains `SourceAccount` and uses that exact pool ARN; the ARN
reference makes the permission depend on the pool without a reverse
CloudFormation dependency.

Approval and denial are votes. A cycle persists at most one vote per reviewer;
the task returns to `OPEN` below threshold and becomes terminal only when one
outcome reaches `required_approvals`. `MORE_INFO_REQUIRED` remains an immediate
waiting transition because it changes the referenced payload cycle rather than
releasing a consequential result.

`MORE_INFO_REQUIRED` is a waiting state, not a terminal state. A host reopens
it only after the referenced business payload version advances. Reopening
increments the review cycle while preserving the deterministic review identity
and immutable decision/event history.
## The call stack

The package exports pure deterministic transitions from `lifecycle/`. Each is
guard-then-`model_copy`; none touches an AWS SDK or injected port. `decisions/`
then builds immutable task/event/decision plans. The host repository commits a
plan atomically and the Durable adapter resumes the workflow after commit.

```text
resolve(task, command, *, now) -> ReviewTask            # record one reviewer vote
├─ [task.version != command.expected_review_version] -> raise ReviewConflict
├─ [task.payload_version != command.expected_payload_version] -> raise ReviewConflict
├─ [task.due_at <= now]                                  -> raise ReviewConflict
├─ [task.state.terminal]                              -> raise ReviewAlreadyResolved
├─ [state != CLAIMED or assigned_reviewer_key != reviewer_key] -> raise ReviewLeaseDenied
├─ [lease_expires_at is None or <= now]              -> raise ReviewLeaseDenied
└─ increment outcome counter; clear lease; version += 1
   ├─ [counter < required_approvals] -> OPEN, decided_at = None
   └─ [counter >= required_approvals] -> APPROVED/DENIED, decided_at = now

claim(task, command, *, now) -> ReviewTask              # take / re-take a lease
├─ [version != command.expected_version]             -> raise ReviewConflict
├─ [task.due_at <= now]                               -> raise ReviewConflict
├─ [task.state.terminal]                              -> raise ReviewAlreadyResolved
├─ [CLAIMED by another and lease still live]         -> raise ReviewLeaseDenied   # steal only after expiry
└─ task.model_copy(state = CLAIMED, assigned_reviewer_key, lease_expires_at = now + lease_seconds, version += 1)

release(task, *, reviewer_key, expected_version, now) -> ReviewTask   # give back a lease
├─ [version != expected_version]                     -> raise ReviewConflict
├─ [state != CLAIMED or assigned_reviewer_key != reviewer_key] -> raise ReviewLeaseDenied
└─ task.model_copy(state = OPEN, assigned_reviewer_key = None, lease_expires_at = None, version += 1)

# Consumer composes the reusable state machine and repository:
ReviewService.decide(identity, review_id, *, outcome, rationale,
                     expected_review_version, expected_application_version,
                     idempotency_key)
├─ authorize reviewer and decision
├─ construct DecisionCommand with resource-policy and distinct local-control evidence
├─ repository.decide_with_subject(review_id, command, ...)
│  ├─ conditionally freeze one canonical attempt envelope
│  └─ one byte-equivalent TransactWriteItems per retry:
│     task CAS + reviewer vote + idempotency
│     + ordered event + audit outbox
│     + application CAS for business mutation, otherwise payload-version ConditionCheck
│     + release authority/intent only at terminal quorum
└─ return DecisionResult(task, decision, replayed, release_pending)
   # release worker sends ResumeCommand and persists Update acceptance
   # workflow terminal activity verifies output/quality and completes release
```

SSE is a read-only projection of durable ordered events. `Last-Event-ID` is
validated by `streaming/`; Consumer reauthenticates and resource-authorizes
each short connection, and API Gateway emits stream timing/access evidence. A
dropped stream does not lose a vote or decision.

The pure transitions may publish `hitl.requested`, `hitl.claimed`,
`hitl.decided`, and `hitl.released` after successful state changes. Evidence
contains only bounded lifecycle fields and purpose-separated opaque references;
sink failures cannot authorize, roll back, or advance state.

## Certification boundary

Certification adapters use in-memory fakes for authorization, persistence,
evidence, and resume ports. The runtime package does not import the testing
suite. Provider-specific atomicity and live workflow behavior are certified by
the adapter owner that supplies those ports.

Live evidence distinguishes two non-interchangeable scopes:

```text
focused_boundary
  synthetic/run-scoped prerequisites allowed
  -> review API + authorization + atomic decision + SSE + release boundary
  -> application_journey_proven = false

full_application_journey
  one typed causal envelope binds:
    application -> workflow/journey -> review subject/workflow -> decision
  -> real input + review request + authorization + atomic decision
  -> durable release + downstream application completion
  -> application_journey_proven = true
```

`HitlCertificationEvidence` enforces this distinction. A focused canary is
valuable boundary evidence but cannot certify Consumer business processing,
real PDF ingestion, or end-to-end application completion. Passing an unrelated
application invocation and a focused review canary does not establish causal
continuity and is rejected.
