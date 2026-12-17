# Architecture

## Configuration ownership

FinOps feature settings belong to `agentic_harness.governance.finops.config`
(`BaseFinOpsConfig`). Consumer specializes and composes that model in
`src/example_application/configs/settings.py`; `agentic-config` is the shared configuration foundation,
not the owner of budget policy.

## Two planes, two clocks

```text
                    request-time plane
 identity/contracts/registry/policy/routing
                    |
                    v
           estimate -> reserve
                    |
                    v
       Gateway / model / tool / runtime
                    |
                    v
            reconcile + UsageEvent
                    |
              Data Firehose
                    |
                    v
 S3 operational facts -------------------+
                                          |
 AWS Data Exports -> CUR 2.0 + FOCUS 1.2 |
                                          v
                                  Glue / Athena
                                          |
                        allocation, reconciliation,
                         showback, unit economics
```

The request-time plane uses a local immutable rate snapshot and an atomic
ledger. It never calls Cost Explorer, CUR, Athena, AWS Budgets, or pricing APIs.
Those services are billing-lag and operational-analysis inputs.

Deployment exposes two distinct environment contracts:

```text
runtime_environment()
  ledger + HMAC reference + signed rate card
  + exact Bedrock billed-resource/IAM-principal attribution references
  + optional validated custom Mantle Project

supported_model_api_environment()
  optional application inference profile + copied source profile
  (supported Bedrock model APIs only; never Mantle/OpenAI Responses)

reconciliation_environment()
  CUR database/table + Athena workgroup/output + billing account
```

The request path therefore has no Athena or billing-report permissions.

## Ownership layers

1. **Contracts** define immutable reference-only ownership, rates, usage,
   budgets, reservations, billing reports, and dependency-inverted ports.
2. **Allocation** conserves shared cost through versioned deterministic rules.
3. **Pricing** calculates with `Decimal`; resource-specific rates take
   precedence over generic operation rates.
4. **Metering** extracts provider quantities and creates immutable usage facts.
5. **Reservations** apply the request cap and 50/70/85/100 action ladder, then
   reserve, commit, or atomically release related budget state.
6. **Providers** implement local backends and lazy AWS adapters. DynamoDB uses
   consistent reads plus version-conditional transactions and v2 namespaced
   keys; Data Firehose is an append-only operational ledger. Legacy budget and
   reservation keys remain readable while writes converge on v2.
7. **Controller** joins reservations to immutable usage facts and
   observability.
8. **Evidence** publishes bounded Contracts envelopes after source operations.
9. **Integrations** derive HMAC-pseudonymous identity/workflow references,
   bounded dimensions, trace references, and provider usage.
10. **Reconciliation** compares operational estimates with normalized billed
    totals using exact arithmetic.
11. **Profiles** select portable standalone or production backends; the
    consuming application still owns concrete values and resources.

## AgentCore and Runtime V2

`AgentCoreAttribution` records stable Harness and Runtime identifiers without
owning either resource lifecycle. Harness ARN/version/endpoint provide the
managed-agent envelope. Runtime ARN/version/endpoint, platform version, compute
type, and actual consumption provide the microVM billing boundary. Runtime
Instances additionally carry capacity-provider, instance-type, configured
vCPU, and configured memory attribution.

Runtime microVM usage supplies actual vCPU-seconds and peak-memory GB-seconds,
normalized to billing hours. Official vended
`agent.runtime.vcpu.hours.used` and
`agent.runtime.memory.gb_hours.used` fields take precedence; legacy
second/hour aliases remain
accepted for migration and local fixtures.
Pre-dispatch admission can use explicit conservative vCPU-second and
GB-second inputs through `agentcore_runtime_reservation_quantities`; those
inputs are budget bounds, not configured infrastructure.
CloudWatch Runtime metrics are operational corroboration, not the bill.
Runtime V2 must match an exact signed rate-card line containing platform and
compute type; a generic or V1 rate produces `unpriced`, never a silent
estimate. MicroVM configured shape is rejected because the service does not
require upfront resource selection. V2 is a microVM platform; Runtime Instances
remain a separate capacity-provider-backed compute and pricing path.

## Reporting and AWS control plane

```text
CostQuery
  -> CostExplorerAdapter
       -> get_cost_and_usage pages
       -> grouped rows (Groups[].Metrics)
       -> exact Decimal totals by period
       -> CostReport

AwsBudgetDefinition
  -> AwsBudgetsAdapter (us-east-1)
       -> describe
       -> create or update
       -> normalized AwsBudgetStatus
```

`CostExplorerAdapter` never trusts `ResultsByTime.Total` for a grouped query;
it sums the returned groups. `CostQuery.end` is exclusive. Optional Billing
View ARNs scope supported queries and budget definitions. Clients and page
iterators are injectable for local verification. New budget definitions use
the current `FilterExpression`/single-`Metrics` family. Existing legacy
`CostFilters`/`CostTypes` are preserved only during limit updates; AIGP
does not emit an invalid or deprecated legacy creation request.

## The call stack

`FinOpsController.begin` is the request-time admission entry (returns a
`BudgetDecision`); `complete` is its reconcile counterpart. Quoted strings are
`BudgetDecision.reason` values.

```text
FinOpsController.begin(*, estimate, allocation, policy) -> BudgetDecision
├─ BudgetGuard.reserve(estimate, allocation, policy)
│  ├─ amount = max(estimate.amount, policy.unknown_rate_reserve) if not PRICED else estimate.amount
│  ├─ [amount > policy.single_request_limit]
│  │     -> BudgetDecision(DENY, allowed=not ENFORCE, "single-request-limit-exceeded")   # terminal
│  ├─ windows = _window_key(limit.window, allocation, now) per policy.limits
│  ├─ reservation = self._ledger.reserve(request, enforce_limits=ENFORCE)   # injected BudgetLedger
│  │     └─ [over aggregate limit] -> None
│  ├─ [reservation is None] -> BudgetDecision(DENY, allowed=False, "aggregate-budget-limit-exceeded")  # terminal
│  ├─ snapshots = self._ledger.snapshots(reservation); maximum_ratio = max(projected/limit)
│  ├─ action ladder: >=1 DENY | >=policy.degrade_ratio DEGRADE
│  │                 | >=policy.owner_alert_ratio OWNER_ALERT | >=policy.notify_ratio NOTIFY | else ALLOW
│  ├─ allowed = not (ENFORCE and action is DENY)
│  ├─ [not allowed] self._ledger.release(reservation); reservation = None
│  └─ BudgetDecision(allowed, action, "budget-<action>", reservation, maximum_ratio)    # terminal
└─ self._emit("finops.budget.decision", {...})            # via _event_hook, fail-open

FinOpsController.complete(reservation, event)             # normal reconcile
├─ DynamoDB: one transaction updates budget + inserts usage-outbox(event_id)
│  └─ Streams/Lambda -> Firehose PutRecord -> conditional delivered ACK
├─ local adapters: commit then append to injected UsageSink
└─ self._emit_usage(event) -> _emit("finops.usage", {...})

FinOpsController.failed_after_dispatch(reservation, event)  # unknown outcome -> charge the reserve
└─ BudgetGuard.commit_reserved -> self._ledger.commit(reservation, reservation.amount) ...
FinOpsController.release(reservation)                       # never billed -> _ledger.release
FinOpsController.record_unreserved(event)                   # usage with no reservation
```

Budget authorization is fail-closed in enforce mode; telemetry (`_emit`) is
fail-open. Hosts that prefer exceptions raise `BudgetDenied(decision)` on a
non-allowed decision themselves; the guard never raises it.

## Consumer adoption

The application composition root is `src/example_application/app/finops_wiring.py`.

- Governed routing authorizes and checks caches first.
- `src/example_application/agentic/inference/llm.py` reserves immediately before each selected target.
- `src/example_application/agentic/gateway/client.py` does the same for MCP tool calls.
- Cache, AgentCore Memory, Runtime, and Evaluation emit usage facts.
- Existing `application_job_id`/OTel trace context joins operational and
  financial evidence end to end.
- `FinOpsEvidence` is composed with Consumer Observability through a Contracts
  `TelemetrySink`; evidence references are purpose-separated and opaque.
- `infra/cloudformation/governance/finops.yaml` supplies the retained AWS data plane and
  deployment outputs consumed as `AGENTIC_FINOPS_*`.
- A configured custom Mantle Project is validated against the workload Region
  and Gateway IAM account. Deployment allowlists `OpenAI-Project` on the
  inference target; Consumer derives the project ID from the ARN and inserts
  it as trusted transport metadata before SigV4 signing. Request payloads
  cannot override that attribution.
- The CUR 2.0 crawler targets the documented
  `<prefix>/<export-name>/data/` path and publishes the deterministic
  `cur2_data` table contract only after the first delivery/crawl.

## Failure behavior

- Unknown rates reserve a configured conservative amount and stay `unpriced`.
- Observe mode records the action that enforcement would have taken.
- Production configuration requires enforcement, DynamoDB, Data Firehose, and
  retained HMAC material.
- A dispatch with an unknown provider outcome commits the reserve rather than
  assuming zero cost.
- Runtime is the exception: its resource/session/allocation correlation is
  persisted before dispatch as a session aggregate. Repeated interactions and
  one-second records accumulate under the same session. No timeout runs while
  any interaction is active; the quiet timeout starts when the last interaction
  completes. Each one-second record is protected by an idempotency marker and
  an atomic additive update. Settlement re-reads the base table consistently,
  corrects reservations, and conditionally transitions only the exact observed
  snapshot; a concurrent late record invalidates and retries the transition.
- A signed rate-card expiry performs one serialized reload and re-verification.
  Failure to obtain a currently valid signed artifact blocks admission.
- Post-provider reconciliation failure is reported through bounded,
  content-free telemetry but does not escape into Routing, which could replay
  an already billed operation. Production never performs the unsafe dual write
  of budget settlement followed by a best-effort Firehose append.
- The base `BudgetLedger` stays portable. Durable AWS composition is detected
  through the optional `TransactionalUsageLedger` capability, preserving
  a-la-carte local and third-party ledger implementations.
- Financial telemetry is fail-open; budget authorization is fail-closed in
  enforce mode.
- AWS adapter errors preserve the operation and provider error code so callers
  can distinguish authorization, configuration, health, and transient faults.

## Evidence flow

`FinOpsController.begin()` records the authoritative `BudgetGuard.reserve()`
decision before optionally publishing `finops.budget.decision`.
`complete()`, `failed_after_dispatch()`, and `record_unreserved()` reconcile and
write the durable usage fact before optionally publishing
`finops.usage.recorded`.

Opaque references join financial facts to a journey or identity without making
those values metric dimensions. Evidence cannot grant budget, release a
reservation, suppress reconciliation, or replace the durable usage sink.

## Runtime usage ingestion

Consumer reserves configured vCPU-seconds and memory-GB-seconds and persists
the Runtime ARN + session ID → interaction reservations/allocation mapping
before dispatch. Actual usage facts come only from AgentCore `USAGE_LOGS`.

```text
AgentCore Runtime (one source per ARN)
  -> CloudWatch Logs V2 PutDeliverySource(logType=USAGE_LOGS)
  -> PutDeliveryDestination(FH) + CreateDelivery
       project + environment + owner-id tags
  -> dedicated Data Firehose
  -> Lambda processor
       lookup deployment inventory by resource_arn
       lookup reservation/allocation by resource_arn + session.id
       atomically reserved estimate -> observed actual + usage outbox in DynamoDB
       Streams/Lambda drains by event_id to operational Firehose
       acknowledge only after Firehose accepts the record
       content-free failure metric/alarm; scheduled GSI sweep retains recovery
  -> encrypted raw/enriched S3 evidence

EventBridge bounded-timeout sweep
  -> consistently re-read the correlation
  -> condition on pending + inactive + exact observed amount + expired cutoff
  -> commit estimate only when no official record arrived
```

The deployment principal requires Logs V2 delivery operations and
`bedrock-agentcore:AllowVendedLogDeliveryForResource`,
`firehose:TagDeliveryStream`, and scoped creation of
`AWSServiceRoleForLogDelivery`; the FinOps stack exposes a narrowly scoped
manager policy and attaches an exact caller-side `sts:AssumeRole` policy to
declared deployment roles. The old account subscription fallback is removed.
Names and tags include a stable project/environment owner ID. Teardown deletes
only exact owned deliveries, then unattached owned sources, then the dedicated
destination; not-found is success and transient conflicts are retried.

Deployment inventory records Runtime ARN, account, Region, version, endpoint,
platform, compute type, signed rate-card version, and exact active-compute
rates. Runtime Instances fail closed until their capacity-provider and
instance-price dimensions are explicitly supported.

## Certification boundary

Local certification uses immutable rate cards, fake ledgers, fixed clocks, and
injected sinks. The manifest contains no account values or credentials.
Cost Explorer, AWS Budgets, DynamoDB, Firehose, and billing reconciliation are
separate applicable live adapters with explicit read/mutation budgets.
