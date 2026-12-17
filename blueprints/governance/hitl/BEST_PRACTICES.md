# Best practices

- Keep authorization and the review transaction server-side; never trust UI
  state, model text, or a Bedrock return-control payload as approval.
- AgentCore Harness inline functions may request external human input, but
  `toolUseId` is correlation rather than authorization. Persist first and
  derive the eventual tool result from the committed review decision.
- Require a human principal, fresh/step-up authentication for consequential
  actions, tenant/assignment checks, and separation of duties.
- When a Cognito user-pool trigger enriches reviewer claims, restrict its Lambda
  resource policy with both the exact user-pool `SourceArn` and
  `SourceAccount`. In CloudFormation, let that ARN reference make the permission
  depend on the pool; do not add the reverse pool-to-permission dependency.
- Claim with a short renewable lease. Expired leases may reopen; terminal tasks
  never do.
- Enforce the review deadline in both pure transitions and the authoritative
  conditional write. A scheduled expiry must compete on the same version as a
  decision, so only one can win.
- Vote with expected task/payload versions and an idempotency key. Enforce one
  vote per reviewer per cycle and update business state/release outbox only
  when the configured approval or denial quorum is reached.
- Never synthesize missing votes in a reusable contract. If an adopter must
  read pre-quorum-schema terminal records, perform and label that attestation
  in the adopter's migration boundary.
- Put the current payload-version check inside the same database transaction as
  every vote. A pre-read is not a concurrency guard; non-terminal votes require
  a transactional condition check, while mutations require a conditional update.
- Put only opaque references and bounded classifications in tasks/events.
- Resume streams from a durable sequence/`Last-Event-ID`; use strongly
  consistent primary-key reads, stop at the first gap, emit heartbeats, and
  intentionally reconnect below an explicit transport timeout and the
  authentication-age boundary. Do not encode a provider-specific timeout in
  the reusable platform. Reauthenticate and reauthorize every connection.
- Separate unsampled decision/authorization audit from sampled traces. Use
  low-cardinality state/source/outcome metric dimensions.
- Correlate review, journey, authority, and reviewer identity with
  purpose-separated `SafeReference` values. Do not put reviewer keys, tenant
  IDs, payload references, or rationale text in telemetry attributes.
- Emit lifecycle evidence after successful transitions; never let an optional
  telemetry sink participate in authorization or state mutation.
- Hold external side effects until all machine and human gates resolve; dispatch
  from an idempotent outbox after commit.
- Translate terminal review evidence into a digest-bound Durable resume command.
  The consumer must CAS its suspended/checkpoint state before re-entering work;
  never call a workload method directly from the review release worker. For
  Temporal, deliver the command as an idempotent Workflow Update with an input
  validator, wait only for `ACCEPTED`, and let a terminal workflow activity
  complete the outbox/status after resumed work. Never hold a Lambda invocation
  open for the workflow result.
- Downscope the application-owned release authority to every effect the resumed
  path actually performs: phase execution, exact agent/runtime delegation,
  exact authority-scoped memory actors or namespaces, and exact tools. Prove
  the production path under enforcement; AgentCore OBO or Gateway policy does
  not implicitly add missing application permissions.
- Authorize the release worker's exact `workflow:resume` boundary immediately
  before any checkpoint CAS, idempotency write, or dispatch. Never impersonate
  the downstream supervisor, and express every grant as action/resource pairs
  so unrelated actions and resources cannot combine.
- Conceal review-resource existence consistently: missing, cross-tenant, and
  otherwise inaccessible review IDs must have the same external HTTP/SSE
  result. Retain the distinct denial/not-found reason only in privacy-safe
  internal authorization and observability evidence.
- Keep the reusable task payload-free. Expose business review context only from
  the adopting application through a distinct resource-authorized,
  whitelist-only projection with access telemetry. Do not pass free-text
  summaries through a regex redactor and call the result PII-free; derive the
  projection from approved classifications, policy identifiers, and schema
  field names.
- Use `review_state_to_context_fragment` for bounded lifecycle facts. Use
  `authorized_review_payload_to_context_fragment` only after resource
  authorization and payload-version verification; Context Compilation then
  performs the destination-specific authorization.
- Validate review SLA and durable workflow lifetime together. The authoritative
  workflow timeout must cover the full review SLA plus a bounded release
  activity window.
- Make frontend authentication explicit. Production may use mTLS-only or
  mTLS plus JWT; JWT mode must receive the exact Secrets Manager ARN and
  matching KMS decrypt permission, while mTLS-only mode must not pretend a token
  is required.
- Use DynamoDB `TransactWriteItems` when task state, ordered events,
  idempotency, business state, authority, and outbox records must change
  all-or-nothing. Allocate event sequence numbers from the task version; never
  count/query the event stream before a write.
- Freeze the exact transaction parameters behind a conditional, strongly read
  attempt record before the first `TransactWriteItems` call. Timestamps,
  authorization evidence, audit records, and host mutations must come from that
  canonical attempt on every retry using the same `ClientRequestToken`.
  Following an ambiguous SDK/service outcome, strongly read the committed
  idempotency result before retrying the byte-equivalent request. Treat
  `IdempotentParameterMismatchException` as a migration/recovery path, never as
  permission to regenerate transaction parameters under the original token.
- Keep reusable repository names provider- and product-neutral:
  `subject_ref`, `updated_subject`, and `decide_with_subject`. Translate legacy
  application-specific storage fields only inside the adopting adapter.
- Keep a review's authoritative write Region single-writer. DynamoDB global
  tables use last-writer-wins reconciliation, so optimistic versions alone do
  not provide cross-Region decision safety.
- For AWS Step Functions, put callback handling in Durable and use Standard
  Workflows with `.waitForTaskToken`; tokens must be returned by a same-account
  principal and should never be exposed as public review IDs. Temporal adapters
  follow the same port and keep workflow history free of applicant data.
- Do not hold a human wait inside the optimized Step Functions
  `InvokeHarness` integration: it is request/response only, has a 15-minute
  task ceiling, and its transformed output omits raw tool-use/reasoning blocks.
- Use AgentCore OBO only for delegated downstream access. Preserve the human
  principal separately and never treat a successfully exchanged token as
  approval evidence.
- A Dogwood temporal policy may require a prior fresh approval before a
  Gateway action, but it covers only the associated Gateway policy session and
  cannot replace the durable review ledger or pre-effect revalidation.
- Treat EventBridge/SQS as notification or outbox delivery, not the source of
  truth for a decision. Consumers must be idempotent and tolerate duplicate,
  delayed, and interleaved stream records.
- Keep image requirements reusable. HITL may declare a generic preparation
  capability such as `hitl-adot-layer`; the consuming application owns the
  concrete layer ARN, Region, download/extraction hook, and CI mapping.
- For a Lambda-backed SQS recovery path, set queue visibility to at least six
  times the function timeout, use at least five receives before parking, and
  keep the durable claim lease longer than one maximum invocation. Encrypt the
  recovery and parking queues with the adopting application's customer-managed
  review key when key control is required.
- For API Gateway REST response streaming, enable JSON access logs containing
  both request IDs and stream timing fields, X-Ray/ADOT tracing, bounded
  throttles, and error-only execution logging. Keep data tracing disabled.
- Expose a review-only route surface from the HITL container. Do not deploy the
  full product API image behind the reviewer authorizer.
- Preserve executable modes when packaging Lambda extensions, reject archive
  traversal/symlinks/special files, and verify every `/opt/extensions` entry is
  executable before building an ADOT-instrumented image.
- Tag the HITL image repository, apply bounded image retention, and declare it
  in the canonical teardown inventory.
- Record resource-aware Cedar authorization evidence separately from local
  assignment and separation-of-duties evidence; never reuse one decision ID
  across those control classes.
- Keep domain decision audit unsampled in the application-owned transactional
  audit outbox and immutable archive. CloudTrail remains the AWS API-activity
  plane. A central security/Observability trail may optionally select the
  review table and write APIs with advanced selectors when that additional,
  chargeable item-level evidence is required; the HITL state stack must not
  create a retained CloudTrail Lake event data store.
- Encrypt review state with a customer-managed KMS key when key control is
  required, scope `kms:ViaService` permissions, retain/deletion-protect critical
  keys, and alarm on disablement or pending deletion.
- Do not duplicate AgentCore Runtime, Identity, Gateway, or Policy behavior in
  HITL. AgentCore provides the hosting/network/workload identity boundary; the
  application still performs resource-level review authorization and commits
  the review lifecycle server-side.

## Certification

- Exercise lifecycle and CAS plans with deterministic in-memory ports first.
- Prove authorization is invoked before every protected transition.
- Prove resume is digest-bound and evidence failure cannot change state.
- Label synthetic, run-scoped API/repository/SSE checks as
  `focused_boundary`; record synthetic prerequisites and leave application
  journey proof false.
- Claim `full_application_journey` only after a real application input reaches
  review, the authoritative decision commits, Durable resumes the real
  workflow, and the application reaches its terminal outcome. For Consumer,
  use the real PDF journey rather than a seeded review record.
- Emit the application, workflow, journey, review, review-subject,
  review-workflow, and decision references in one typed evidence envelope.
  Require the review subject and workflow to match the certified application
  and workflow.
- Never infer full-journey success by joining an ordinary invocation status to
  an unrelated focused canary.
- Validate certification evidence so a synthetic prerequisite or absent journey
  proof cannot be reported as full end-to-end success.
- Leave database atomicity and workflow delivery to provider-specific adapters
  and their own live probes.
