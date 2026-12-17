# Best Practices

## Let Orchestration choose every transition

Inject a `TransitionProvider` backed by the versioned orchestration plan. Do not
copy phase order into Durable storage or a worker. The legacy `steps` argument is
for migration only.

## Authorize before every reuse boundary

Reload current authority before:

- executing a step;
- using a completed checkpoint;
- evaluating or accepting a skip/cache result;
- resuming an external wait; and
- returning terminal completion.

Prior execution does not grant current authority.

## Scope attempts per step

Count failures by `(execution_id, step_id)`. A transient extraction failure must
not consume the assessment retry budget. Classify validation, authorization,
contract, verification, and budget failures as non-retryable.

## Make side effects idempotent

Assume at-least-once execution. Derive side-effect keys from stable values such
as:

```text
H(execution_id, step_id, logical_side_effect, contract_version)
```

Persist the external effect or receipt before committing the Durable
checkpoint. A crash between the effect and checkpoint must replay safely.

## Use conditional claims and fencing

A persistent local-style backend must atomically:

1. acquire/renew a lease;
2. increment or preserve the fencing token;
3. reject commits from stale tokens;
4. reject commits after cancellation; and
5. checkpoint once.

Lease expiry alone is insufficient because an old worker may still be running.

## Bind every idempotency key to a request digest

An exact replay returns the existing result. Reusing a key for a different
request fails closed. Apply this to start, suspend, resume, cancel, compensation,
external callbacks, and side effects.

## Keep Durable payloads reference-only

Store opaque references and digests, not credentials, claims, applicant data,
PDFs, prompts, model/tool content, or review comments. Sensitive content remains
in the owning encrypted store.

When resumed state must enter a model or agent handoff, verify the checkpoint
and output digest first, rehydrate through the owning persistence port, then use
`durable_state_to_context_fragment`. Context Compilation must reauthorize and
minimize it for the exact destination; a prior checkpoint is not current access.

## Treat waits as generic

Durable may persist `ExternalWait(review_task_ref)` but must not import HITL.
The HITL adapter reloads and authorizes the decision, then sends a typed
`ResumeCommand` through a consumer-owned command port. That port must perform a
real conditional state transition or workflow signal/update before work resumes;
a callback that directly invokes workload code is not durable continuation.

## Run Temporal securely in production

Use `validate_production_config` and require:

- pinned mTLS certificate material;
- AES-256-GCM payload and failure encryption;
- frontend authorizer credentials;
- private networking owned by deployment;
- heartbeat interval shorter than heartbeat timeout;
- explicit Workflow ID conflict/reuse policies;
- stable Worker deployment name and immutable build ID; and
- replay tests before promotion.

Do not silently fall back to plaintext or the local backend.

## Heartbeat periodically

Long Temporal Activities should heartbeat throughout execution with only bounded
progress metadata: step ID, attempt, and coarse progress class. Surface
cancellation promptly and never checkpoint success after cancellation.

## Preserve compatibility intentionally

Existing `DurableEngine`, `CheckpointStore`, `StepRunner`, and
`agentic_harness.execution.durable.temporal` imports remain supported. New implementation code
should use ownership paths so the compatibility layer can eventually be removed
with a deliberate migration.
