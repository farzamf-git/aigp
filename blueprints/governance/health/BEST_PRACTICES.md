# Best practices

- Emit a one-minute heartbeat with a short lease and alarm on missing data as
  breaching using M-of-N evaluation. Keep the heartbeat interval shorter than
  the evidence TTL and make lifecycle start/stop idempotent.
- Use AgentCore `/ping` for process/platform liveness and a reserved,
  side-effect-free
  `agentic.health.check@v1` invocation for readiness.
- Model Runtime V1 and V2 explicitly. With V2, complete stable initialization
  before `app.run()`, keep expiring credentials/time/random identifiers in the
  request path, and do not use snapshot-copied PID/hostname as instance identity.
- Treat AgentCore `HealthyBusy` as alive and ready, not degraded. Track work
  saturation separately.
- Validate Runtime V2 against its current Region allowlist. Independently,
  Runtime Instances require an application-supplied, reviewed Region allowlist
  and exact capacity-provider reference. Capacity-provider-backed Instances do
  not imply V2; validate both provider dimensions without coupling them.
- Treat `ActiveSessionCount` as an account/Region/service gauge. Resolve
  `bedrock-agentcore` quota `L-3E5722B2` from the account's applied Service
  Quotas value, then the exact AWS default quota. Permit a positive explicit
  override, but fail closed when neither API nor override yields capacity.
  Record the resolution source and never attribute the result to one Runtime.
- Treat `CPUUsed-vCPUHours` and `MemoryUsed-GBHours` as consumption, not
  percent utilization. Query the documented `Service`, `Resource`, and
  optional `Name` dimensions, expose bounded window totals/rates, and keep
  saturation UNKNOWN unless a provider-backed capacity denominator exists.
- Emit only AgentCore's documented `Healthy` or `HealthyBusy` `/ping` values.
  Application readiness belongs in the reserved readiness contract; native
  unhealthy state is an HTTP error, not an invented `Unhealthy` status string.
- Probe the actual Gateway path separately from runtime self-reporting.
- Reconcile external probe targets after concrete Runtime ARNs exist; creating
  a foundation stack before Runtime deployment is not sufficient.
- Stage oversized reconciliation templates through the deployment-owned,
  customer-KMS-encrypted artifact bucket. Preserve existing stack parameters
  and change only the concrete Runtime target map and scoped invoke resources.
- Use EventBridge Scheduler for recurring external probes. Disable flexible
  windows for cadence-sensitive readiness, bind an exact Lambda target role
  to a dedicated schedule group, bound retry age to no more than one cadence,
  and alarm a customer-KMS encrypted standard SQS DLQ. Grant DLQ/KMS access to
  the exact execution role; do not add an account-wide
  `scheduler.amazonaws.com` KMS grant.
- Reserve Lambda concurrency at one for a single fleet collector and keep its
  operations side-effect-free and monotonic. Probe Runtime targets concurrently
  inside that one collector, using one bounded no-retry Runtime client call per
  invoke/stop/delete operation. This gives every target enough time to enter
  its `finally` cleanup path without allowing overlapping fleet collectors.
  Scheduler retries may repeat a delivery, but no two collector executions may
  probe the same reserved AgentCore health session concurrently.
- Derive one opaque, deterministic AgentCore health session ID from each exact
  Runtime ARN and named endpoint qualifier. Pass the same qualifier to invoke
  and stop. Do not mint a new session on every tick: every distinct session
  can provision isolated compute and consume active-session capacity.
  After each readiness invocation, call `StopRuntimeSession` in a `finally`
  path with the exact Runtime ARN and session ID. Treat an already-absent
  session as idempotent cleanup and any other stop failure as an unhealthy
  probe; never retain a paid readiness session between ticks.
- For Runtime Instances, stopping one runtime is not infrastructure cleanup.
  After `StopRuntimeSession`, call `DeleteCapacityProviderSession` for the
  probe-owned capacity-provider session so its EC2 instance, network
  interfaces, and retained volumes are deprovisioned. Scope IAM to the exact
  capacity-provider ARN and fail the probe closed when deletion fails.
- Run full synthetic business/evaluation fixtures less frequently and only
  against isolated synthetic data.
- Use p90/p99 latency and error rates, not averages or raw error counts.
  Application Signals latency SLO contracts must carry an explicit validated
  statistic and 60-900 second period; use `p99` and 60 seconds by default.
- Keep CloudWatch dimensions bounded to application, component type,
  environment, Region, facet, and status. Component IDs, sources, journeys,
  tenant references, and identity references belong in evidence/log fields
  rather than metric dimensions.
- Persist the health signal before best-effort telemetry. A telemetry outage
  must not change liveness, readiness, expiry, aggregation, or routing gates.
- Treat scheduled Runtime probes as reachability producers, not process
  owners. Validate their producer/facet pair before persistence. Runtime-self
  liveness/readiness must originate inside the Runtime lifecycle through
  `HealthService`, even when an external probe triggers the reserved request.
- Use a monotonic conditional write for latest evidence so a delayed scheduled
  invocation cannot replace a newer signal.
- Treat identity/policy/guardrail denials as governance signals; only abnormal
  system failure or availability loss degrades component health.
- Deny new routing and deployment promotion for unhealthy, unknown, stale, or
  draining targets while preserving in-flight durable work.
- Restrict detailed dependency evidence, traces, and logs more tightly than the
  fleet summary.
- Use one exact `HealthScope` for every write and query. Never scan a shared
  health table. Apply `dynamodb:LeadingKeys` to the deployment scope and pair
  every multivalue condition with `Null: false`.
- Prefer 2-of-3 missing-data-breaching alarms and a composite serving alarm;
  use exact component snapshots, not a fleet aggregate, for CD candidates.
- Use Application Signals SLO budget reports for service reliability and
  Synthetics for external request-path reachability. Keep business/evaluation
  journeys separate from cheap readiness probes.
- Materialize every enabled health intent through Deployment. A foundation may
  record an endpoint-bound probe as deferred, but promotion must fail closed
  until the API/Gateway endpoint, VPC, artifact bucket, KMS key, and pinned
  Synthetics runtime are concrete.
- Register Synthetics and Application Signals evidence sources only after their
  deployment resources exist. Future resource names are intent, not evidence,
  and must not introduce an `UNKNOWN` source into a critical facet.
- Keep agent process health and Runtime platform health separate. The Runtime
  contract supplies liveness/readiness plus validated platform, compute, and
  capacity-provider metadata; provider utilization remains advisory and may
  legitimately be `UNKNOWN`.
- Use `serving_status` for routing and deployment promotion. Use the complete
  `status` and `advisory_status` for operator investigation, dashboards, and
  remediation. Never make optional dependency or utilization telemetry
  masquerade as an unavailable serving target.
- Certify each boundary with its owned evidence. Runtime certification must
  fail closed on stale or unhealthy required facets, but it must not relabel an
  independently reported Gateway/provider dependency advisory as a failed
  heartbeat. Preserve dependency status and reason codes for the dedicated
  Gateway and provider gates.
- Pin the newest reviewed non-deprecated Synthetics runtime available in the
  deployment Region. For Node.js/Puppeteer 13.1 and later, use the
  `@aws/synthetics-puppeteer` and `@aws/synthetics-logger` namespaces.
- Require every generated canary role to carry an application-owned
  permissions boundary. The CloudFormation execution role may create or mutate
  only ownership-tagged canary roles with that exact boundary and may pass
  them only to Lambda or Synthetics.
- Supply AWS Health service mappings and their event ARN families together.
  Reject either input alone so `DescribeAffectedEntities` never renders an
  empty IAM resource list.
- Derive Synthetics freshness from `Timeline.Completed`/`Timeline.Started`.
  Combine `State` with `TestResult`; RUNNING is BUSY, failed is UNHEALTHY, and
  ambiguous or missing timeline/result data is UNKNOWN.
- Consume AWS Health as dependency evidence only when the account support plan
  and permissions provide it. Query both the workload Region and `global`
  through the documented US East endpoints. Count account impact only from
  affected entities explicitly returned with `statusCode=IMPAIRED`; resolved,
  pending, unknown, and unimpaired entities must not poison the gate. Map
  endpoint/subscription failure to UNKNOWN. It is not a substitute for
  workload probes.
- Share metrics/logs cross-account through Deployment-owned OAM links only
  with explicit metric-namespace and log-group allowlists. CloudWatch OAM
  cannot apply link filters to traces or Application Signals, so a
  filtering-required Health link must reject those signal types rather than
  silently share them. Keep tenant identifiers out of metric dimensions and
  use separate source resources when tenant-isolated sharing is required.
  Resolve the actual deployment account through STS and reject a source-account
  declaration that differs from it.
- Detect unexpected AgentCore control-plane mutations from CloudTrail, while
  retaining the application authorization ledger as the user/agent decision
  record.
- Create Route 53 health checks only for an actual Route 53 failover policy.
- Roll out routing enforcement in observe/shadow mode before active exclusion.
- Keep load-balancer liveness and readiness endpoints cheap and
  unauthenticated; put fleet inventory, dependencies, evidence, and traces
  behind enterprise identity and policy.
- Encrypt persisted evidence, enable PITR, and use TTL for cleanup. Expiry in
  the domain model remains authoritative because DynamoDB TTL is asynchronous.

## Certification

- Use a fixed clock to test expiry, bootstrap, and aggregation deterministically.
- Prove missing or stale evidence never becomes healthy.
- Keep local provider projections structural and network-free.
- Register downstream Routing and CD use of Health in those consumer manifests,
  not in Health.
