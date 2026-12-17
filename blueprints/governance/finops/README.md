# Agentic FinOps

`agentic-finops` is a framework-neutral library for deterministic cost
estimation, real-time budget reservations, durable usage facts, shared-cost
allocation, and billing reconciliation in agent systems.

> **Target (plan CTL-7, EXE-7):** five budget levels (account, line of business, use case, agent by workload identity, session by a Dogwood `sum` policy), each with a limit and a breach action (warn, throttle, refuse). Today's code reserves request, workflow, day and month budgets per namespace. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Prices model, tool, cache, runtime, memory, retrieval, and evaluation usage
  deterministically from immutable rate cards.
- Reserves request/workflow/day/month budgets before dispatch, then commits or
  releases them without replaying a billable operation.
- Appends content-free usage facts and emits privacy-safe decision evidence.
- Reads grouped Cost Explorer totals, converges AWS Budgets, and reconciles
  operational estimates with billed cost outside the request path.
- Attributes AgentCore Harness, Runtime, model, tool, memory, cache, retrieval,
  and evaluation usage without making high-cardinality identities billing tags.
- Lets each application supply its own budgets, dimensions, rate cards,
  resource bindings, and business thresholds.

## Ownership-based package structure

```text
agentic_harness.governance.finops/
├── contracts/       immutable models and provider-neutral ports
├── allocation/      deterministic shared-cost policy
├── pricing/         immutable rate cards and exact Decimal estimation
├── metering/        provider usage extraction and UsageEvent construction
├── reservations/    admission, reserve, commit, release, and controller
├── reconciliation/ estimate-versus-billed comparison
├── providers/
│   ├── local/       in-memory budget and append-only usage backends
│   └── aws/         DynamoDB, Data Firehose, Cost Explorer, AWS Budgets
├── evidence/        Contracts evidence envelopes
├── integrations/    Identity, Observability, Bedrock, and host adapters
└── profiles/        reusable config plus standalone/production selections
```

The root `agentic_harness.governance.finops` module is the stable SDK. Legacy modules such as
`agentic_harness.governance.finops.config` remain thin compatibility imports; new code should use the root SDK or the
ownership-specific package.

## Configuration ownership

`agentic_harness.governance.finops.config` owns the reusable `BaseFinOpsConfig` settings.
Consumer subclasses and composes them in `src/example_application/configs/settings.py`;
`agentic-config` supplies only shared configuration primitives.

## What it provides

- Immutable allocation, rate-card, usage, policy, reservation, decision, and
  allocation-rule models.
- Exact `Decimal` pricing from versioned, effective-dated rate-card snapshots.
- Explicit `priced`, `partial`, and `unpriced` outcomes. Unknown usage is never
  silently valued at zero.
- Atomic workflow/day/month reservations with per-request hard limits.
- Atomic, idempotent multi-reservation release for model plus Gateway setup
  failures; callers never unwind related reserves one at a time.
- One atomic application → tenant → workload/agent → user → workflow hierarchy.
- An explicit 50/70/85/100 action ladder: notify, owner alert, degrade, deny.
- Thread-safe in-memory and optimistic-transaction DynamoDB ledgers.
- Versioned, application/environment/scope/tenant/subject namespaced budget and
  reservation keys, with legacy-key reads during migration.
- Reservation reconciliation against actual model, cache, tool, runtime,
  memory, retrieval, and evaluation consumption.
- A DynamoDB transactional usage outbox with DynamoDB Streams/Lambda delivery
  to Data Firehose, plus an in-memory usage sink for local hosts. The optional
  `TransactionalUsageLedger` port keeps this durability capability separate
  from the base `BudgetLedger`, so other backends remain a-la-carte.
- Read-only Cost Explorer reporting with explicit exclusive end dates,
  Billing View support, pagination, and deterministic grouped totals.
- AWS Budgets create/update/read support through the `us-east-1` control-plane
  endpoint, including Billing View-scoped budgets. New definitions use the
  current `FilterExpression` plus exactly one `Metrics` value; deprecated
  legacy scopes remain update-preserved but cannot be newly created.
- Deterministic shared-cost allocation with a conservation invariant.
- Deterministic estimate-versus-billed reconciliation.
- Provider-neutral budget/usage evidence over `agentic-contracts`.
- Optional identity, trace, Bedrock request-metadata, Converse usage, and
  `agentic-observability` adapters.
- AgentCore Runtime vended-usage extraction and documented CloudWatch metric
  dimensions. One CloudWatch Logs V2 `USAGE_LOGS` delivery is attached to each
  Runtime and enriched from deployment inventory keyed by Runtime ARN. Runtime
  V2 microVMs use official `agent.runtime.vcpu.hours.used` and
  `agent.runtime.memory.gb_hours.used` observations and
  can never inherit a V1 rate. Explicit conservative
  vCPU-second/GB-second inputs support pre-dispatch reservation without
  pretending that a configured microVM shape exists.
- Runtime session aggregates accept repeated interactions and every one-second
  usage record. The quiet timeout starts only after the last active interaction,
  and late provider actuals correct an earlier estimate settlement. Atomic
  record markers, additive updates, conditional settlement snapshots, and
  bounded retries prevent concurrent timeout/late-record loss.
- Token admission uses a tokenizer-independent UTF-8 byte upper bound, so
  long-context requests cannot be priced with a cheaper short-context tier.
- KMS-signed, effective-dated S3 rate-card artifacts verified for binding,
  integrity, and freshness on every access. Expiry triggers one atomic refresh;
  unavailable or stale replacement data fails closed.

## Request-flow placement

```text
authenticate + establish job authority
  -> validate contract and authorize target
  -> exact/semantic cache lookup
  -> route selection
  -> FinOps estimate + atomic reserve
  -> Gateway / model / tool invocation
  -> actual usage extraction
  -> reservation reconciliation + durable UsageEvent
```

Cache hits do not reserve provider cost. Every retry or failover target gets its
own reservation. A denial cannot weaken identity, policy, contracts, guardrails,
or human review.

Cost Explorer and AWS Budgets adapters are reporting/control-plane integrations.
They are never called by `FinOpsController.begin()` or another invocation-path
method.

Runtime deployments receive only ledger, usage, HMAC, signed-rate, and
Bedrock attribution references. CUR reconciliation accepts an exact billed
resource plus invoking IAM roles, matches both the durable role ARN and its
documented STS assumed-role session ARN form, and pseudonymizes principal data.
When configured, a custom Mantle Project is selected by a deployment-trusted
`OpenAI-Project` header on the allowlisted AgentCore Gateway inference target.
Caller-provided values cannot replace it. Without that configuration, the
untaggable Mantle default project plus the Gateway execution-role principal
remains the attribution boundary. Application inference profile ARNs are
exposed only through the separate
`supported_model_api_environment()` contract
for Bedrock model APIs that support them; they are never substituted into
Mantle/OpenAI Responses model configuration. Deployment separately registers immutable
Runtime version/platform/compute/rate inventory and converges per-Runtime Logs
V2 delivery by assuming the stack-owned delivery-manager role. Missing Logs V2
or AgentCore permissions fail deployment convergence. CUR 2.0 and Athena
references are exposed through a separate
offline reconciliation environment.

## AgentCore GA attribution

- AgentCore Harness has no separate orchestration fee. Its financial envelope
  records Harness ARN/version/endpoint, while cost comes from Runtime, model,
  Memory, Gateway/tools, observability, storage, and networking.
- Harness tags propagate to managed Runtime, endpoint, and managed Memory.
  Separately created Gateway, Memory, tools, and storage must be tagged by their
  owning deployment modules.
- AgentCore Gateway supports an allowlist of request headers per target.
  Consumer derives `OpenAI-Project` only from its validated custom Project ARN,
  publishes that header in the inference target's
  `metadataConfiguration.allowedRequestHeaders`, and signs the request after
  inserting the trusted project ID. The Gateway execution role is scoped to
  that exact Project ARN. If no custom Project is configured, Consumer
  reconciles the default-project resource ID plus the Gateway execution-role
  principal. Application inference profiles remain available only for
  supported Bedrock Runtime model APIs. Provider request IDs and invocation
  logs reconcile request-level tokens; CUR 2.0 remains the
  invoice-authoritative aggregate source.
- Runtime V2 (`platformVersion=V2`) is a distinct pricing dimension. MicroVMs
  require no configured resource shape: actual vCPU-seconds and peak-memory
  GB-seconds are normalized to hours and matched to an exact signed
  `V2/microvm` rate. Configured vCPU/memory belongs only to Runtime Instances
  and their capacity-provider/instance-type attribution; V2 is not applied to
  the Instances compute type.

## Example

```python
from decimal import Decimal

from agentic_harness.governance.finops import (
    AllocationContext,
    BudgetGuard,
    BudgetLimit,
    BudgetPolicy,
    BudgetWindow,
    CostEstimator,
    EnforcementMode,
    InMemoryBudgetLedger,
    RateCardLine,
    RateCardSnapshot,
    StaticRateCardProvider,
)

rates = StaticRateCardProvider(
    RateCardSnapshot(
        version="approved-2026-09",
        lines=(
            RateCardLine(
                service="amazon-bedrock",
                operation="converse",
                unit="input_tokens",
                unit_size=Decimal("1000"),
                price_per_unit=Decimal("0.001"),
            ),
        ),
    )
)
estimate = CostEstimator(rates).estimate(
    service="amazon-bedrock",
    operation="converse",
    quantities={"input_tokens": 1200},
)
decision = BudgetGuard(InMemoryBudgetLedger()).reserve(
    estimate=estimate,
    allocation=AllocationContext(
        application="claims",
        environment="prod",
        use_case="document-review",
    ),
    policy=BudgetPolicy(
        ref="claims-finops@v1",
        mode=EnforcementMode.ENFORCE,
        single_request_limit=Decimal("1"),
        limits=(
            BudgetLimit(window=BudgetWindow.DAY, amount=Decimal("100")),
        ),
    ),
)
```

`FinOpsEvidence` can be injected into `FinOpsController` to emit
`finops.budget.decision` and `finops.usage.recorded` envelopes with opaque
journey/identity/allocation references. Production settlement and the durable
usage-outbox insert are one DynamoDB transaction; evidence delivery remains
independent and cannot allow a denied request or erase a usage fact. Principal,
workflow, trace, target, and agent references are
excluded from metric dimensions.

The outbox processor emits a content-free
`finops.usage_outbox.delivery_failed` log and CloudWatch metric whenever a
record cannot reach Data Firehose. Stream retries and the scheduled pending
index sweep retain the item. Scheduled recovery drains bounded pages
incrementally with a remaining-time guard, so a large outage backlog cannot be
fully buffered before delivery begins. Successful delivery is acknowledged
with a conditional update while its immutable accounting evidence remains
persistent. Delivery does not schedule deletion or release an idempotency
claim. Delivery is at-least-once, so downstream consumers deduplicate by
`event_id`. See the [persistent accounting storage contract](../../docs/accounting-retention.md)
for logical deadlines, legacy compatibility and the separate adoption boundary.

AWS clients are imported lazily. The core package requires only Pydantic.
Contracts evidence and Observability adapters remain optional extras.

Consumer adopts the SDK in `src/example_application/app/finops_wiring.py`: it selects concrete budgets,
rate-card lines, dimensions, HMAC references, DynamoDB/Firehose resources, and
business use cases while AIGP retains all arithmetic, reservation,
provider, evidence, and failure semantics.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).

Consumer deployment publishes the processor and signed rate card but never
mutates account billing configuration. After tagged resources exist, a billing
administrator explicitly runs:

```bash
uv run --no-sync python -m example_application.scripts.tools.bootstrap_finops_billing activate
uv run --no-sync python -m example_application.scripts.tools.bootstrap_finops_billing certify
```

Consumer also scopes Temporal Bedrock invocation to configured
profile/model/project ARNs and ingests Runtime `USAGE_LOGS` through
project/environment-owned Logs V2 resources. Deployment roles receive an
explicit caller-side `sts:AssumeRole` grant; teardown verifies ownership tags,
deletes in dependency order, retries transient conflicts, and treats already
missing resources as successful convergence.

## Certification

The application-neutral manifest registers exact arithmetic, reservation
semantics, architecture/contracts, and FinOps-owned consumption of Config,
Contracts evidence, Identity allocation context, and Observability telemetry.
Metered consumers own proof that they invoke FinOps correctly.
