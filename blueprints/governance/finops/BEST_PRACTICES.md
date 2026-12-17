# Best Practices

## Attribution

- For Mantle/OpenAI Responses, use a tagged Project plus IAM-principal data
  when the client can select it. AgentCore Gateway supports allowlisted target
  request headers: derive `OpenAI-Project` from trusted deployment
  configuration, declare it through
  `metadataConfiguration.allowedRequestHeaders`, insert it before SigV4
  signing, and scope IAM to the exact Project ARN. Never trust a caller-supplied
  project header. When no custom Project is configured, reconcile the exact
  default-project resource ID plus the Gateway IAM principal instead. Use
  tagged application inference profiles only with Bedrock
  model APIs that support them; never pass an application-profile ARN as a
  Responses model identifier.
- Enforce AgentCore's propagated-header limits before signing: 1–10 declared
  names, each at most 100 characters; printable-ASCII values no larger than
  4 KB; names use only alphanumerics, hyphens, and underscores; reject the
  complete AgentCore restricted-header set plus reserved `X-Amz-*` and
  `X-Amzn-*` prefixes.
- Match CUR 2.0 caller identity against both the configured IAM role ARN and
  its `arn:...:sts::...:assumed-role/<role-name>/<session>` representation;
  AWS billing data can contain either principal form.
- Tag stable Bedrock application inference profiles, Mantle Projects where supported,
  and AgentCore resources by application, use case, environment, owner, and
  cost centre.
- Use Bedrock `requestMetadata` only for invocation-log correlation. It does not
  create Cost Explorer or CUR allocation dimensions.
- Never create an inference profile, CloudWatch metric, or AWS resource per
  caller, session, request, or consumer application.
- Send unmatched spend to an explicit `Unallocated` category.

## Rate cards and calculations

- Load approved rates out of band and give each snapshot an effective date,
  source, currency, and immutable version.
- Verify signed rate-card validity on every access. Refresh under a single
  process lock and fail closed if the replacement is absent, expired, not yet
  valid, incorrectly bound, or has an invalid signature.
- Store decimal values as strings and calculate with `Decimal`, never binary
  floating point.
- Do not call a pricing API during an invocation.
- Treat provider discounts, commitments, credits, and shared infrastructure as
  reconciliation adjustments rather than silently changing request-time rates.

## Budgets

- Reserve the maximum permitted response, workflow steps, retries, fan-out, and
  tool calls before dispatch.
- Release setup-coupled reservations such as model plus Gateway admission in
  one idempotent ledger transaction.
- Apply hard per-call caps even when aggregate budget remains.
- Start in observe mode, compare decisions with production outcomes, then move
  production to enforce.
- Make overrides identity-authorized, reasoned, time-bounded, and auditable.
- On ledger uncertainty, preserve a policy-defined critical safe route; never
  grant an unlimited fallback.

## Reconciliation and reporting

- Keep CUR 2.0 for detailed AWS reconciliation and FOCUS for normalized
  reporting.
- Crawl the Data Exports `<prefix>/<export-name>/data/` folder, not the parent
  export prefix; verify the generated Glue table after the first delivery.
- Treat Cost Explorer end dates as exclusive.
- When a Cost Explorer request uses `GroupBy`, calculate totals from
  `Groups[].Metrics`; do not depend on `ResultsByTime.Total`.
- Use `UnblendedCost` by default and explicitly exclude credits/refunds when
  the intended view is gross operational consumption.
- Scope supported Cost Explorer and AWS Budgets operations with a Billing View
  ARN when an enterprise billing boundary exists.
- Create new AWS Budgets definitions only with `FilterExpression` plus exactly
  one `Metrics` value. Preserve an existing legacy `CostFilters`/`CostTypes`
  scope during a limit-only update, but do not create a deprecated half-schema.
- Create AWS Budgets clients in `us-east-1`, regardless of the workload Region.
- Inject SDK clients and page iterators in tests; keep AWS calls out of
  deterministic unit tests.
- Join operational and billed facts on stable resource/profile, time window,
  account, Region, and versioned allocation references.
- Validate CUR 2.0 SQL against a representative delivered-schema fixture.
  For the certified Parquet/Glue shape in this repository, the `project` tag is
  `resource_tags['user_project']`; do not reuse legacy `user:project` column
  syntax.
- Publish estimate-versus-bill variance and unallocated spend.
- Use versioned request/token/runtime/storage drivers for shared Gateway,
  observability, cache, vector, runtime, and memory costs.
- Do not present estimated cache savings as negative billed cost.

## Security and operations

- Encrypt the budget ledger/outbox, HMAC secret, stack-owned Firehose
  destination, billing bucket, Glue access, and Athena results with a
  customer-managed key.
- Use retained state, PITR, S3 versioning, public-access blocks, TLS-only bucket
  policies, and least-privilege consumer roles.
- Keep identity/workflow/trace references HMAC-pseudonymous in financial facts.
- Pass those values as purpose-separated `SafeReference` evidence references;
  do not publish principal, workflow, agent, target, or trace references as
  metric dimensions.
- Emit budget evidence after the decision and usage evidence after durable
  reconciliation/write. Optional telemetry must not alter either path.
- Never dual-write settlement state and Firehose. Persist the usage envelope in
  the same DynamoDB transaction, drain it by stable `event_id`, and acknowledge
  only after Firehose succeeds. Consumers must deduplicate by `event_id`
  because DynamoDB Streams and Lambda are at-least-once.
- Drain scheduled outbox recovery page by page with a bounded per-invocation
  record budget and remaining-time guard. Never enumerate an unbounded outage
  backlog in Lambda memory before attempting delivery.
- Keep failed items pending, emit content-free failure telemetry, and recover
  from a bounded pending-item index. Never turn a permanent delivery failure
  into an acknowledged or silently dropped usage fact. Retain pending and
  delivered accounting evidence without physical TTL. Delivery acknowledgement
  does not prove protected dependencies closed or authorize claim reuse.
- Alert on ledger contention, Firehose delivery errors, missing prices,
  reconciliation variance, anomaly findings, and rising unallocated cost.
- Never raise a post-provider telemetry error in a way that causes routing to
  replay an already billed operation.
- Translate AWS adapter failures with the exact operation and provider error
  code; do not swallow access-denied, invalid-view, or unhealthy-view failures.
- Never perform billed-cost arithmetic with binary floats or manually inferred
  totals.
- Treat Harness as an attribution envelope, not a separately priced service.
- Propagate low-cardinality cost tags to every separately owned AgentCore
  resource; do not assume Harness propagation reaches Gateway, external tools,
  BYO Memory, storage, or networking.
- Record Runtime platform and compute type. Price microVMs from observed actual
  vCPU-seconds and peak-memory GB-seconds; never invent a configured microVM
  shape. Keep configured shape only for Runtime Instances/capacity providers.
  Never price Runtime V2 with V1 or generic rates; absence of an exact signed
  line is `unpriced`.
- Use AgentCore Runtime metrics and vended usage logs as operational evidence,
  then reconcile to CUR 2.0 as the billing authority.
- Use one Logs V2 `USAGE_LOGS` delivery source per Runtime ARN. Never install an
  account-wide subscription fallback that can capture unrelated log groups.
- Persist Runtime deployment inventory and the resource/session reservation
  mapping before invocation. Aggregate all one-second records and repeated
  interactions in the session. Start the quiet timeout only after the final
  active interaction completes, and permit late authoritative usage to correct
  an estimate settlement.
- Read both the exact Runtime version and its named endpoint before persisting
  inventory. The delivery manager therefore needs scoped
  `GetAgentRuntime` and `GetAgentRuntimeEndpoint` on owned Runtime ARNs; do not
  replace those reads with account-wide AgentCore permissions.
- When the inventory ledger uses a customer-managed key, grant the delivery
  manager only the ledger key operations required through
  `kms:ViaService=dynamodb.<region>.amazonaws.com` and the owning account.
  Do not grant direct or cross-service use of the FinOps key.
- Protect each one-second record with a durable idempotency marker and an
  atomic additive update. Re-read timeout candidates consistently and make the
  final state transition conditional on pending state, inactivity, the exact
  observed aggregate, and the timeout cutoff. Retry contention and correct
  already-committed reservations rather than losing a late record.
- Converge Logs V2 through a stack-owned assumed deployment role and fail the
  deployment when delivery, AgentCore authorization, inventory, or processor
  publication cannot be completed.
- Grant the delivery manager the documented Firehose stream-tag and scoped
  Logs delivery service-linked-role permissions. Grant each declared deployment
  role caller-side `sts:AssumeRole`; a trust policy alone is insufficient.
- Give every Logs V2 destination, source, and delivery a stable
  project/environment owner ID. Refuse name collisions, and during teardown
  delete only matching owned resources in dependency order. Treat not-found as
  converged and retry transient conflicts. Resolve ownership with
  `ListTagsForResource` because Logs V2 `Describe*` responses do not include
  resource tags.
- Activate user-defined cost-allocation tags only in an explicit billing-admin
  bootstrap after tagged resources exist. Keep deployment and certification
  read-only with respect to account billing settings.
- Keep Runtime SDK/version support in the Runtime/Deployment owners. FinOps
  consumes injected platform/compute attribution and actual usage; it does not
  create runtimes.

## AIGP integrations

- Establish Identity before deriving financial ownership. Do not accept raw
  principal, tenant, or cost-centre labels from request payloads.
- Validate Contracts and authorization before FinOps reservation; a cost
  allowance cannot grant target authority.
- Let Routing choose an allowed target, then reserve that exact attempt.
- Let Cache bypass provider reservation only after normal authorization and
  validation; still meter the cache operation.
- Meter Evaluation as its own usage kind and keep evaluation release gates
  independent from spending decisions.
- Carry bounded, low-cardinality fields through Observability and put
  principal/workflow/trace joins in opaque evidence references.
- Let Deployment provide resource names and secret references; the reusable
  package never embeds application stack names or business thresholds.

## Production agent operating patterns

- Charge orchestration overhead explicitly: classifiers, planner turns, agent
  hops, duplicated context, tool discovery, and verification consume resources.
- Reserve the whole authorized parallel wave before dispatch. Release unused
  reservation at fan-in and retain partial consumption when one sibling fails
  after another has incurred cost.
- Prefer deterministic dispatch for known typed operations. Avoiding an
  unnecessary classifier/model call is a budget control as well as a latency
  optimization.
- Compare prompt-policy estimates at promotion with actual inference tokens and
  alarm when prompt growth consumes response or workflow budget.

## Certification

- Use exact `Decimal` fixtures and fixed effective dates locally.
- Prove denial, commit, release, idempotency, and reconciliation without AWS.
- Keep billing APIs outside request-path certification and explicitly budget
  every provider call.
- Register metered-consumer behavior in the consumer manifest, not as a reverse
  FinOps edge.
