# Best practices

- Run deterministic local checks before provider or model calls.
- Execute reusable and adopted plans through `LifecycleOrchestrator`; keep
  application runners as thin catalog/reporting adapters.
- Group phase probes by one focused capability command and memoize the exact
  command result; do not rerun the same test group for contracts, architecture,
  and integration labels.
- Treat required, optional, and not-applicable evidence explicitly.
- In strict mode, never turn degraded provider behavior into a passing release
  certificate. Let diagnostic collectors opt into `continue_on_degraded` only
  when a downstream summary is the explicit enforcing failure boundary.
- Keep execution dependencies separate from evidence-only causal dependencies;
  the latter must invalidate stale proof without causing read-only profiles to
  deploy infrastructure.
- Declare provider-live obligations in the owning capability manifest and make
  the adopter map every selected requirement to passing concrete evidence.
- Declare budgets before execution and fail before exceeding them.
- Share one attempt ledger across runner, adapter, and SDK layers.
- Never retry authorization, validation, quota, or business/model failures.
- Persist only bounded, sanitized, digest-bound evidence.
- Normalize provider-created duplicate representations in provider-specific
  Testing adapters, and retain conflicting duplicate keys for strict
  application evaluation.
- Keep context-compilation certification content-free: applications supply
  expected destinations and plan IDs while the reusable evaluator enforces
  opaque identity references, tactic evidence, and field allowlists.
- Scan consumer source for context-sensitive calls and require an explicit
  boundary-proof keyword. Runtime proof prevents accidental bypass; static
  validation prevents a newly introduced call site from reaching production.
- Resolve artifact paths through `EvidenceWorkspace`; reject absolute paths and
  traversal, and publish completed files atomically.
- Keep raw subprocess/provider output out of results; sanitize streams before
  persistence and remove local evidence locations from portable records.
- Use a fenced lease for every mutating plan and bind resume state to the exact
  plan digest. Acquire it lazily at the first mutation, not while local or
  read-only prerequisites are running.
- Continuously heartbeat below the TTL while a mutation is executing. Stop and
  join the heartbeat worker before accepting or checkpointing its result, and
  revalidate ownership before every later mutation.
- Treat heartbeat or fencing loss as a failed probe and a permanent mutation
  barrier for the remainder of the run. Never checkpoint or resume a success
  produced after ownership became uncertain.
- Retry a DynamoDB lease write exactly once only for explicit transient
  transport or service faults. Never retry conditional-check, ownership,
  authorization, validation, or configuration failures.
- A lease-release failure must fail an otherwise successful run. If another
  exception is already active, preserve it and attach the release failure as
  diagnostic context instead of masking the primary cause.
- Keep DynamoDB lease tombstones after release so fencing tokens cannot reset;
  expiry controls acquisition, not record deletion.
- Materialize work items before dispatch and reject missing/out-of-order
  dependencies or AWS mutations without concurrency keys.
- Delegate teardown to immutable `agentic-deployment` plans; Testing must never
  discover or delete cloud resources itself.
- Journal deterministic resource intent before provider creation and persist
  exact typed references immediately when returned. Then merge the probe result
  into `resource-manifest.json` so exceptions, resume, and teardown retain the
  latest ownership record.
- Keep application adoption code outside the reusable package.
- Validate application adoption through `ApplicationAdoptionManifest`; do not
  teach the reusable package the meaning of consumer assertions.
- Require exact adapter ordering and complete provider-live mappings before
  allowing application or provider probes to run.
- Run `deployment-contract` before acquiring credentials for mutation. Add
  packaging and container-parity probes to that profile rather than discovering
  import, schema, or entrypoint defects in AWS.
- Derive IAM checks from explicit provider-operation inventories.
- Model infrastructure references as logical producer/consumer keys; keep live
  identifiers and secrets out of testing contracts.
- Record generated container inputs with their preparation reason.
- Replay sanitized lifecycle states with a fake clock before exercising
  eventual consistency in AWS.
- Use capability impact to reduce retained-provider canaries, while preserving
  the adopter's complete E2E release gate.
- Preserve `plan.json`, `summary.json`, `summary.md`, `results.xml`, sanitized
  command evidence, and resume state as one run artifact bundle.
