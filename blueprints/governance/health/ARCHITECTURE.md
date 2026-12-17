# Architecture

## Ownership map

```text
contracts/
  models.py ───── scoped vocabulary, producer contracts, gate decisions
  ports.py ────── store, inventory, authorization and evidence ports

domain/
  aggregation.py ─ freshness and facet aggregation
  dependencies.py  dependency-DAG composition

lifecycle/
  runtime.py ───── Runtime V1/V2 readiness + heartbeat scheduling

storage/
  backends.py ──── in-memory + scoped/exact-query DynamoDB

services/
  fleet.py ─────── snapshots, topology, routing and CD promotion gates

integrations/
  projections.py ─ Registry/Routing/Evaluation projections
  producer_signals.py ─ Durable/FinOps/CloudTrail translators
  aws.py ──────── AgentCore, AWS Health, Application Signals, Synthetics
  specs.py ────── Deployment/Observability materialization intent
```

## Configuration ownership

Health feature settings belong to `agentic_harness.governance.health.config`
(`BaseHealthConfig`). Consumer specializes and composes that model in
`src/example_application/configs/settings.py`; `agentic-config` remains the shared configuration
foundation rather than the owner of health policy.

```text
Identity/policy ── authorized exact HealthScope
                             │
runtime heartbeat ───────────┤
Runtime V1/V2 readiness ─────┤
AgentCore control status ────┤
external/Synthetics probe ───┼─> HealthSignal ─> HealthStore
Application Signals SLO ─────┤                        │
AWS Health / CloudTrail ─────┤                        ▼
Durable/Evaluation/FinOps ───┘                 HealthService
                                                   ├─ protected fleet/API
                                                   ├─ dependency topology
                                                   ├─ routing gate
                                                   └─ candidate CD gate
```

`ComponentRef` uses stable Registry/deployment references. `HealthSignal`
contains one facet, source, status, observation time, expiry, bounded reason
code, and optional trace reference. `HealthService` aggregates latest evidence
without interpreting missing telemetry as success.

Required facets are resolved by `HealthPolicy.required_facets_by_kind`.
Applications may override individual kinds through their Health configuration;
unspecified kinds retain the reusable defaults:

```text
agent                         liveness + readiness + reachability
API/Gateway/MCP/tool/target   reachability
worker                        readiness
dependency                    dependency evidence
Runtime/Harness/instance/
capacity provider             platform
```

The core contains no application imports, no authentication implementation, and
no mandatory AWS SDK import. DynamoDB and observability are adapters.

```text
Registry/deployment refs ──projection──> ComponentRef
Runtime local checks ──────────────────> liveness/readiness
RuntimeHeartbeat lifecycle ────────────> periodic liveness/readiness leases
scheduled Runtime probe ───────────────> reachability
passive observability ─────────────────> latency/reliability/saturation/utilization
durable execution ─────────────────────> durability
evaluation ────────────────────────────> quality
memory/cache/policy adapters ──────────> memory/cache/governance
                                             │
                                             ▼
                                  expiring latest evidence
                                             │
                       ┌─────────────────────┼─────────────────────┐
                       ▼                     ▼                     ▼
                 protected fleet API   CloudWatch alarms    routing decision
```

The DynamoDB partition key is:

```text
application#opaque-tenant-ref#environment#account#region
```

The sort key is:

```text
component#kind:id#facet#source
```

Every read is an exact partition query, optionally with a component prefix.
There is no table scan. IAM uses `dynamodb:LeadingKeys` for the deployment
scope. TTL removes obsolete evidence while aggregation independently checks
`expires_at`, so delayed TTL deletion cannot make stale data healthy.

## Runtime semantics

```text
AgentCore control plane READY ── platform resource can accept traffic
AgentCore /ping ──────────────── process/platform health
agentic.health.check@v1 ──────── application/dependency readiness
passive route outcome ────────── request-path reachability/reliability
evaluation fixture ───────────── business quality
```

V1 starts the container for a session. V2 restores a prepared snapshot.
`RuntimeHealthResponse.platform_version` keeps those semantics explicit.
`HealthyBusy` maps to `BUSY` while `alive=True` and `ready=True`. Runtime
Instances are identified by a capacity-provider configuration; their provider
status is an additional platform facet, never synthetic process liveness.

CloudWatch resource usage is deliberately separate from saturation:

```text
ActiveSessionCount + exact account/Region quota
  -> account/service SATURATION

CPUUsed-vCPUHours + MemoryUsed-GBHours
  -> Service + Resource [+ Name] dimensions
  -> bounded window totals and average vCPU/GB rates
  -> UNKNOWN UTILIZATION (no documented capacity denominator)
```

This evidence can be graphed and trended, but cannot mark one Runtime busy or
healthy. A consumer with a real capacity denominator may inject a separate,
explicit saturation producer.

The official `/ping` value is only `Healthy` or `HealthyBusy`. A failed native
health check is represented by a non-200 response. The reserved
`agentic.health.check@v1` response therefore carries application `ready=false`
without inventing an `Unhealthy` native ping value.

Managed AWS AgentCore Harness is optional. `GetHarness`/`GetHarnessEndpoint`
provide exact control-plane status; no readiness invocation is invented where
the service exposes none.

## Bootstrap, draining, and dependencies

```text
registered target
  ├─ fresh evidence exists ───────────── normal fail-closed gate
  ├─ UNKNOWN + bootstrap lease active ─ one bounded route may establish evidence
  └─ UNKNOWN + lease expired ────────── blocked

draining target = alive, not ready, not routable
```

The service resolves dependency edges within the same `HealthScope`. Critical
dependency `UNKNOWN`, `UNHEALTHY`, or `DRAINING` makes the parent unavailable.
Optional dependency loss degrades the complete operational view but does not
change serving health. `HealthSnapshot.serving_status` is derived only from
required facets and critical dependencies; `advisory_status` carries optional
facets and dependencies. Routing and promotion use the serving view. Fleet
summaries publish both count sets so platform/utilization records are not
mistaken for duplicate unhealthy agents. Missing inventory and cycles are
explicit reason codes.

`RuntimeHeartbeat` is deliberately transport- and store-agnostic. A host binds
it to startup/shutdown, an application-selected interval shorter than the
evidence TTL, and a responder configured with the application's component,
checks, store, and telemetry hook. External scheduled probes remain separate:
they prove the deployed request path and can wake or detect an unavailable
Runtime even when no business traffic is present.
## The call stack

`RuntimeHealthResponder.__call__` is the primary local runtime contract (evaluate
readiness, publish evidence, answer). `HealthService.snapshot`/`gate` aggregate
fleet evidence. Quoted strings are `HealthStatus` / reason values.

```text
RuntimeHealthResponder.__call__(_context=None) -> dict
├─ for name, check in self._checks:                      # injected ReadinessCheck probes
│     ├─ try: ok, reason = check() (bool | (bool, str))
│     ├─ except Exception: ok, reason = False, f"{name}-check-failed"    # never propagates
│     └─ [not ok] ready = False; reasons.append(normalize(reason))
│           # uppercase, spaces -> underscores, truncate to 128 characters
├─ status = HEALTHY if ready else UNHEALTHY
├─ [self._service is not None]:                          # optional HealthService seam
│     └─ try: service.publish(HealthSignal(LIVENESS, HEALTHY)); publish(READINESS, status)
│        except: pass                                    # evidence sink, not a prerequisite
└─ return RuntimeHealthResponse(alive=True, ready=ready, status, reason_codes).model_dump()

RuntimeHeartbeat.start() -> daemon thread -> _run(): while not stop: publish_once() -> self._responder()

HealthService.snapshot(component) -> HealthSnapshot
├─ resolved = self._resolve(component)                   # [not found] -> raise KeyError
├─ critical_facets = policy.required_facets_for(resolved.kind)
└─ aggregate_health(resolved, self._store.signals(resolved), policy, now)   # injected HealthStore
   ├─ reduce to latest per (facet, source); partition fresh vs stale (is_stale)
   ├─ per facet: _worst(values) via _SEVERITY
   │    (HEALTHY<BUSY<DEGRADED<DRAINING<UNKNOWN<UNHEALTHY)
   ├─ serving ladder over required facets:
   │    UNHEALTHY -> UNKNOWN -> DRAINING -> DEGRADED -> BUSY -> HEALTHY
   ├─ advisory ladder over remaining facets
   └─ complete status combines both views without changing serving eligibility

HealthService.gate(component, scope=...) -> HealthGateDecision
├─ try: snapshot = self.snapshot(component)  except KeyError -> allowed=False "health-component-not-found"
├─ UNKNOWN + bootstrap_until > now -> "health-route-bootstrap"
└─ allowed = HEALTHY/BUSY or (DEGRADED and policy allows)
      -> "health-route-allowed" | "health-route-blocked-<status>"
```

`HealthService.publish()` persists the source signal first, then optionally
emits `health.lifecycle.signal` for liveness/readiness or `health.signal` for
other facets through `HealthEvidence`. Component and journey identity are
caller-supplied opaque references. The Observability adapter is a separate
optional composition seam and is not imported by the health core.

## AWS ownership

- Health reads AgentCore/AWS Health/Application Signals/Synthetics through
  injected clients and emits portable evidence.
- The AgentCore CloudWatch adapter reads provider-native Runtime usage
  dimensions and account/service session capacity. It never relabels
  consumption units as percentages.
- Observability owns OpenTelemetry/CloudWatch agent configuration, Application
  Signals service identity, CloudTrail destinations/query, OAM sinks/links,
  and telemetry access.
- Deployment owns SLO and canary materialization, the scheduled
  Lambda/EventBridge collector, exact read IAM, CloudWatch alarms/composites,
  DynamoDB/KMS/log groups, and teardown.
- Deployment's generic `HealthObservabilityMaterializer` consumes only
  provider-neutral deployment specs and AWS coordinates. Consumer supplies
  service/SLO inventory, endpoint references, VPC coordinates, artifact
  storage, a pre-created canary permissions-boundary ARN, and concrete feature
  choices.
- Health expresses OAM sharing as exact account/Region coordinates plus
  metric-namespace and log-group allowlists. Deployment validates those
  coordinates against the sink ARN and the actual STS deployment account, then
  renders `AWS::Oam::Link`
  `LinkConfiguration`. A filtering-required link accepts only metrics and logs;
  unfilterable traces or Application Signals are rejected before
  CloudFormation.
- Health SLO intent carries the CloudWatch statistic and evaluation period.
  Deployment renders both into `SliMetric`; Consumer uses latency `p99` over
  60 seconds and an explicit availability statistic.
- Consumer deployment resolves AgentCore active-session quota from Service
  Quotas (`bedrock-agentcore`, `L-3E5722B2`), falling back only to AWS's exact
  default-quota API. The value and source flow into runtime configuration;
  unresolved or non-positive capacity blocks deployment.
- Foundation materializes endpoint-independent SLO, OAM, and CloudTrail
  resources and records deferred canaries. CD resolves API/Gateway endpoints
  and fails closed unless every enabled canary is materialized.
- Route 53 remains absent unless the application supplies an owned hosted zone,
  record, and failover policy.

```text
Health specs                 Consumer inventory/config
    |                                 |
    +---------- translation ----------+
                      |
                      v
        Deployment ObservabilityDeploymentSpec
                      |
                      v
       HealthObservabilityMaterializer (CloudFormation)
          |          |          |           |
   App Signals   Synthetics     OAM     CloudTrail rule/log

EventBridge Scheduler (Deployment-owned, dedicated Health schedule group)
  group-scoped exact role ── bounded retry ──> KMS-encrypted SQS DLQ + alarm
  one schedule tick ──────────────────> Lambda reserved concurrency = 1
                                               │
Scheduled collector                             │
  exact SLO names ───────────────┐
  exact canary names ────────────┼─> producer/facet validation
  AWS service codes ─────────────┘             │
                                               v
                                   monotonic scoped HealthStore
                                               │
                                        ├─ fleet/API views
                                        ├─ dependency-aware routing gate
                                        └─ candidate CD promotion gate

Scheduled fleet collector ── bounded parallel Runtime probes
                              └─ Runtime ARN + qualifier ─> stable session ─> readiness
                                  │
                                  └─ finally StopRuntimeSession
                                      └─ Instances only:
                                         DeleteCapacityProviderSession
                                                   └─> reachability
RuntimeHealthResponder ─── HealthService/runtime_self ──────> liveness/readiness
```

The transport-owned scheduled collector cannot manufacture Runtime-self
evidence. It validates every proposed signal against
`producer_facet_policy()` before the conditional write; unsupported
producer/facet combinations fail before persistence.

Every DynamoDB policy using `ForAllValues:StringEquals` on
`dynamodb:LeadingKeys` also requires `Null: false`; a missing request context
key can never satisfy the scope restriction vacuously.

## Certification boundary

Local certification uses fixed clocks, in-memory stores, and structural
provider records. Adapter references are resolved only by the testing suite.
AWS status, SLO, Runtime, and Synthetics probes remain separately selected,
read-only or lifecycle-governed live checks.
