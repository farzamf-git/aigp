# agentic-health

Reusable, multi-tenant health governance for agents, runtimes, tools, APIs, MCP
servers, workers, dependencies, and optional AWS-managed agent subjects.

## What it does

- Defines scoped, expiring health evidence for liveness, readiness,
  reachability, dependencies, reliability, latency, saturation, utilization,
  durability, quality, memory, cache, governance, FinOps, and platform state.
- Aggregates evidence through a dependency-aware DAG without treating missing
  telemetry as success.
- Separates required serving health from advisory operational health. Routing
  and promotion use required facets and critical dependencies; optional
  dependencies and capacity/utilization signals remain queryable advisories.
- Applies configurable minimum facets by component kind, so APIs, Gateways,
  MCP servers, tools, workers, Runtime resources, Harness resources, and
  capacity providers can become healthy from evidence they can actually own.
- Provides Runtime V1/V2 readiness responses, `HealthyBusy` mapping, periodic
  heartbeats, exact-query DynamoDB persistence, routing and candidate-specific
  CD gates.
- Adapts current AgentCore Runtime, endpoints, managed Harness, Runtime
  Instances capacity providers, AWS Health, Application Signals SLO reports,
  and CloudWatch Synthetics through optional AWS ports.
- Integrates Identity, Observability, Contracts, Config, Deployment, Runtime,
  Registry, Routing, Gateway, Durable, Evaluation, and FinOps without importing
  their application implementations.

Applications supply component inventory, dependency criticality, authorization,
AWS resource names, probes, remediation policy, and user interfaces.

## Ownership structure

```text
agentic_harness.governance.health/
├── contracts/       immutable vocabulary and public ports
├── domain/          freshness, aggregation, dependency DAG semantics
├── lifecycle/       Runtime readiness and heartbeat lifecycle
├── storage/         in-memory and DynamoDB adapters
├── services/        fleet, topology, routing and promotion decisions
└── integrations/    public adapters to AIGP modules and AWS services
```

The old flat module paths remain thin compatibility facades. New code should
import from the ownership packages or the stable top-level `agentic_harness.governance.health`
surface.

## Configuration ownership

`agentic_harness.governance.health.config` owns reusable `BaseHealthConfig` settings, including
application/tenant/environment/account/region scope, leases, finite bootstrap,
AWS mechanism selectors, and Route 53/OAM opt-ins.
Consumer subclasses and composes them in `src/example_application/configs/settings.py`;
`agentic-config` supplies only shared configuration primitives.

## Integration contract

- Runtime calls `HealthCheckRequest.from_payload` before business dispatch and
  delegates to `RuntimeHealthResponder`.
- Runtime V1 and V2 remain explicit. `/ping` is the AgentCore process/platform
  contract; the reserved invocation is dependency/application readiness. V2
  snapshot-safe startup and `HealthyBusy` do not turn activity into liveness.
- Managed AgentCore Harness and Runtime Instances are optional subjects through
  `AgentCoreControlPlaneAdapter`; Consumer does not adopt either by default.
- Runtime hosts may attach `RuntimeHeartbeat.start`/`stop` to their lifecycle.
  The reusable scheduler emits immediately and then on the application-selected
  cadence; it does not choose component identity, persistence, or AWS resources.
- Registry records and governed route targets are projected through adapters;
  this package does not discover or select them.
- Routing accepts an injected `HealthGateDecision`; circuit breaking, retry,
  failover, and degradation remain routing responsibilities.
- Evaluation results become expiring `QUALITY` signals, never authoritative
  application decisions.
- Durable publishes durability/backlog evidence. FinOps publishes advisory
  budget pressure only; neither can claim process liveness.
- Application Signals SLO reports and Synthetics runs are translated through
  AWS adapters. Resource materialization remains with Observability/Deployment.
- Scheduled probes are external evidence producers. A scheduled Runtime probe
  publishes reachability and must not relabel a remote response as Runtime-self
  liveness/readiness. Runtime-owned `RuntimeHealthResponder` calls publish
  those facets through `HealthService`.
- Consumer runs external collection with EventBridge Scheduler rather than a
  legacy scheduled rule. A dedicated Health schedule group is the
  confused-deputy boundary for the exact-purpose execution role. That role,
  rather than an account-wide Scheduler service-principal grant, owns the
  exact Lambda, DLQ, and KMS permissions. Retries remain inside the current
  cadence, exhausted deliveries enter a customer-KMS-encrypted standard SQS
  DLQ, and Lambda reserved concurrency prevents collectors from overlapping.
  Runtime targets are probed concurrently inside that single invocation with
  bounded, non-retrying Runtime API calls, so a slow cold start cannot keep
  another target from executing its mandatory session cleanup.
- Every Runtime endpoint receives one deterministic, opaque
  `agentic-health-v1-*` session identifier derived from its invoked Runtime ARN
  and named endpoint qualifier. The same qualifier is sent to both
  `InvokeAgentRuntime` and `StopRuntimeSession`.
  The scheduled collector always calls `StopRuntimeSession` with that exact
  Runtime ARN and session identifier in a `finally` path after readiness
  invocation, including failed invocations. This preserves stable correlation
  and idempotent cleanup without retaining a paid microVM session between
  schedule ticks. An already-absent session is successful cleanup; any other
  cleanup failure makes the probe unhealthy.
- When Consumer selects Runtime Instances, deployment supplies the exact
  capacity-provider ARN. The collector additionally calls
  `DeleteCapacityProviderSession` for its own deterministic probe session after
  stopping the runtime, preventing scheduled readiness checks from retaining
  EC2/EBS-backed capacity. The permission is conditional and scoped to that
  provider only.
- AWS Health queries both the workload Region and `global` through supported
  `us-east-1`/`us-east-2` endpoints. Only affected entities whose current
  status is explicitly `IMPAIRED` confirm account impact; public and scheduled
  events remain advisory, and an unavailable AWS Health API produces expiring
  UNKNOWN evidence.
- Synthetics translation uses the run timeline and both `State` and
  `TestResult`; RUNNING is BUSY and polling never refreshes an old result.
- Deployment pins the current reviewed Synthetics runtime and new `@aws/*`
  library namespaces; Health remains runtime-version agnostic beyond carrying
  validated configuration.
- AWS Health service targets and exact event ARN families are a paired
  deployment contract. Partial configuration fails before CloudFormation.
- Runtime control-plane reads return verified platform, compute, Region, and
  capacity-provider metadata.
- `ActiveSessionCount` is account/Region/service-scoped and becomes SATURATION
  only with a positive quota resolution. An explicit application override wins;
  otherwise deployment resolves `bedrock-agentcore` quota `L-3E5722B2` from
  the applied Service Quotas value and then the exact AWS default value. Both
  sources absent or non-positive is a deployment failure, never a silent zero.
  The signal is never attributed to one Runtime.
- `CPUUsed-vCPUHours` and `MemoryUsed-GBHours` use the documented `Service`,
  `Resource`, and optional `Name` dimensions. They publish bounded totals and
  average vCPU/GB rates as UNKNOWN UTILIZATION instead of invented percentages.
- `HealthEvidence` emits provider-neutral `health.signal` and
  `health.lifecycle.signal` envelopes through a Contracts `TelemetrySink`.
- `HealthObservabilityHook` is an optional composition adapter that emits safe
  events and bounded counters through `agentic-observability`; exporter setup
  remains with the host application.
- Identity and policy protect fleet APIs and evidence. Health never implements
  authentication or grants access.

Every persisted/query operation carries a `HealthScope`:
`application + tenant reference + environment + account + region`. DynamoDB
uses that complete scope as the partition key and queries it directly; fleet
enumeration never scans the table.

Component and caller identity belongs in opaque `SafeReference` values.
CloudWatch metric dimensions are restricted to application, component type,
environment, region, facet, and status;
component IDs and journey/identity references remain evidence or log fields,
not dimensions.

## Consumer adoption

The Consumer composition in `src/example_application/app/health.py` defines one exact system scope,
agents, API, Gateway,
Gateway targets, tools, MCP, and Temporal worker dependencies. It uses
DynamoDB persistence, periodic Runtime self-reporting, scheduled active probes,
identity-authorized `/api/v1/health` views, CloudWatch dashboard/alarms,
evaluation quality signals, a finite bootstrap window, dependency-aware
observe/enforce routing, and candidate-specific CD readiness.
Promotion supplies the signed source revision as each candidate's required
version. Runtime-owned liveness/readiness must carry that exact revision;
absent or older evidence is rejected. CD separately binds the deployed
release, manifest digest, and artifact digest before the Health gate can pass.
Consumer resolves that revision once from explicit signed release evidence,
the source-publisher manifest, CodeBuild source identity, or Git HEAD; present
inputs must agree. Its deployment adapter injects the revision into local and
managed image builds, the OCI revision label, baked build manifest, and the
non-secret Runtime `GIT_SHA` environment field. AgentCore's service-assigned
immutable Runtime version and named endpoint remain Deployment-owned provider
identity because they exist only after the update; Health resolves them from
the control plane rather than pretending they are image metadata.

Gateway tool calls publish passive reachability for the concrete tool, the
Gateway, and the MCP surface. Scheduled probes own API and agent reachability;
Runtime self-report owns agent liveness/readiness; Durable owns worker
readiness. Tests prove every Consumer inventory kind can reach HEALTHY under
the configured facet contract.

The scheduled Consumer health probe also polls resource-scoped AgentCore
Runtime CPU/memory consumption and publishes it through persisted Health
evidence and the Observability hook. Deployment resolves account/service
`ActiveSessionCount` capacity before rendering the stack and exports both the
positive value and its source to Consumer runtime configuration. The reusable
resolver accepts an injected Service Quotas client; it does not own Consumer
credentials or deployment policy.
Its Scheduler delivery DLQ is alarmed independently and is also included in the
serving-health composite alarm, so transport failure cannot look like a healthy
fleet while evidence merely ages out.

`health_aws_materialization_spec()` declares Application Signals SLOs,
Synthetics probes, alarm intents, OAM sharing requirements, Route 53 failover
constraints, and CloudTrail detections for Deployment/Observability adapters.
Its OAM intent names the exact source account, monitoring account, Region,
metric namespaces, and log groups. Consumer translates a filtering-required
link to metrics and logs only; Deployment fails closed for traces or
Application Signals because AWS OAM has no link-level filter for those signal
families. The materialization context also carries the caller's actual STS
account, and Deployment rejects an OAM source account that differs from it.
Application Signals latency objectives carry an explicit CloudWatch statistic
and 60-900 second period; Consumer adopts `p99` over 60 seconds.
`health_aws_evidence_targets()` separately maps the concrete SLO names, canary
names, and AWS service codes to Consumer component references. The scheduled
Deployment collector reads those exact resources and writes expiring
reliability, reachability, and dependency signals into the same scoped
`HealthStore` used by fleet views, routing gates, and CD promotion gates.
Foundation deployment registers only provider resources that already exist;
Synthetics and Application Signals targets are registered after Deployment has
materialized them, so a future resource name cannot poison a healthy critical
dependency with `UNKNOWN` evidence.
Certification keeps component and dependency assertions explicit: Runtime
health requires fresh kind-specific facets (agent liveness/readiness/
reachability and Runtime platform), while Gateway/provider availability is
proved by its dedicated interface and observability probes. Dependency
degradation remains visible in the evidence envelope and fleet aggregate; it is
not misreported as a failed Runtime heartbeat. `HealthSnapshot.status` remains
the complete operational view, while `serving_status` is the authoritative
routing/promotion view and `advisory_status` reports optional degradation.
Before persistence, it enforces the canonical producer/facet policy exported by
this capability and applies the same monotonic latest-signal write condition as
`DynamoDBHealthStore`. Its Runtime invocation proves reachability only; the
invoked Runtime publishes its own liveness/readiness through
`RuntimeHealthResponder` and `HealthService`. The collector separately validates
the Runtime contract's platform version, compute type, and capacity-provider
binding and publishes the Runtime `platform` facet.
`agentic-deployment` renders those intents into the separate
`example-agent-health-observability` stack. Foundation deployment may defer
endpoint-bound canaries explicitly; the CD entrypoint requires complete
materialization before promotion. Governed hard teardown removes this consumer
stack before the retained Health evidence stack.

## Certification

The manifest registers deterministic aggregation, ownership/import boundaries,
public contracts, and Health-owned adapters that consume Config, Contracts,
Observability, Registry inventory, Durable facts, and FinOps advisories.
Runtime, Routing, Gateway, and CD own proof that they consume Health decisions.
