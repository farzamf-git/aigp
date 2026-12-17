# agentic-deployment

Reusable lifecycle planning and AWS deployment mechanics for agentic systems.
AIGP owns deterministic plans, safe execution, and provider adapters. A
consumer owns concrete resource names, regions, dependencies, and retention
policy.

> **Target (plan BLD-1, EXE-1, EXE-9, X-7):** Build's CI produces a signed hook-up kit (change-set template, a parameter file per stage, IAM and KMS policies, analysis results, one kit digest), and Execution applies it through the per-stage Step Functions hook-up flow. Temporal Cloud and self-run Temporal stay on the roadmap; the Temporal test networking below is a test aid. The AgentCore Runtime CDK construct (`cdk/agentcore-runtime.ts`) is to be deleted (v27, X-7) in favour of the guarded CloudFormation fragment; the code is still present today. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

The opt-in [reviewed deployment checkpoint](REVIEWED_DEPLOYMENT.md) binds
preparation evidence to existing governed execution. Its service-neutral
contracts support injected readiness/preview ports; the initial CloudFormation
adapter separates review from execution for one existing stack.

## What it does

- Models immutable deployment inventories and soft/hard lifecycle plans.
- Recursively freezes JSON-only plan metadata; unsupported objects and
  non-finite numbers are rejected instead of being stringified into a digest.
- Orders producers and consumers through a validated dependency graph.
- Produces stable plan digests for CD approval and audit correlation.
- Executes deploy, teardown, reconciliation, and rollback through injected ports.
- Normalizes asynchronous resources through reusable
  create/stabilize/use/delete/verify-absent lifecycle barriers with bounded
  polling and provider request-ID evidence.
- Requires Identity/Policies authorization, Config references, Observability
  evidence, Health drain, CD approval, and IAM lifecycle adapters in governed
  profiles without importing those AIGP packages.
- Provides exact-resource AWS cleanup adapters, CloudFormation change-set
  deployment, ECR artifact operations, RDS final-snapshot safety, and CodeBuild
  evidence.
- Keeps templates up to 51,200 bytes inline and automatically stages larger
  templates as private, encrypted, content-addressed S3 objects when the
  consumer configures an artifact bucket.
- Materializes provider-neutral Health observability intent into Application
  Signals SLO, Synthetics, OAM, and CloudTrail/EventBridge resources without
  importing Health or application code.
- Renders explicit Application Signals SLI statistics and 60-900 second
  periods, and binds OAM source ownership to the actual deployment AWS account
  supplied by the host context.
- Passes an optional reviewed CloudFormation service-role ARN on both stack
  update and change-set creation. Consumer CD uses a dedicated
  health-observability role rather than granting CodeBuild direct service
  mutation.
- Requires a version-tagged or digest-pinned CloudWatch
  agent/Application Signals collector image; mutable `latest` and untagged
  references fail configuration validation.
- Renders availability as an Application Signals fault-rate ceiling
  (`LessThanOrEqualTo`) and gives Synthetics the required wildcard
  `s3:ListAllMyBuckets` permission while keeping bucket reads and artifact
  reads/writes resource-scoped. SSE-KMS access is limited to
  `GenerateDataKey`/`Decrypt` through the regional S3 service and the exact
  artifact bucket/prefix encryption context.
- Requires a pre-created permissions boundary on every generated Synthetics
  execution role. The generated stack cannot increase effective permissions
  through arbitrary inline policy text.
- Pins Consumer canaries to the latest reviewed supported Puppeteer runtime
  and renders scripts with the current `@aws/synthetics-puppeteer` and
  `@aws/synthetics-logger` namespaces.
- Deletes AgentCore Gateway targets and Registry records across every page,
  waits for asynchronous absence, and binds deletion to approved name, ARN,
  account, Region, and tag facts.
- Retries a failed CloudFormation network stack only after the exact failed
  subnet/security-group dependencies are confirmed released; arbitrary
  `DELETE_FAILED` resources remain terminal.
- Recognizes AgentCore-managed `agentic_ai` ENIs and waits within the documented
  shared-ENI release window instead of failing at the generic network timeout;
  service-managed interfaces are never force-detached.
- Reconciles generated CloudFormation physical names through provider ownership
  tags instead of assuming every secret name contains the application token.
- Accepts standard `application`, `project`, `workload`, or CloudFormation stack
  ownership keys, while still requiring the selected value to contain the
  consumer-configured guard token.
- Keeps Object Lock COMPLIANCE CMKs usable by canceling pending deletion and
  enabling the key before reporting protected retention.
- Provides a read-only residual audit that checks owning service APIs, classifies
  active, retained, pending-deletion, terminal-metadata, and unknown results,
  and can scan every enabled Region plus global services.
- Preserves the original flat imports and `ResourceSweeper` as a compatibility
  surface while new consumers use inventories and lifecycle engines.

## Certification

`certification/manifest.json` registers local plan/digest, lifecycle/teardown,
and Observability-port proofs. Provider-live certification remains an adopter
concern and must execute an immutable Deployment plan through injected ports;
the Testing capability never implements a second cleanup engine.

## Ownership-based structure

```text
agentic_harness_delivery.deployment/
├── contracts/          resources, plans, results, privacy-safe evidence
├── planning/           dependency graph, plan builders, diff, SHA-256 digest
├── provisioning/       CloudFormation, ECR artifacts, CodeBuild evidence
├── lifecycle/          deploy, teardown, reconciliation, rollback
│                       + normalized asynchronous resource lifecycle
├── cleanup/
│   ├── protocols.py    cleaner port, context, result, registry
│   ├── ownership.py    pre-provider exact-name guard
│   ├── retained.py     retained-data reconciliation with KMS last
│   └── aws/            service-family cleanup adapters
├── integrations/       structural Identity/Policy/Obs/Health/Config/CD/IAM ports
├── profiles/           local, production, soft teardown, hard teardown
├── compatibility.py    established flat imports
├── observability.py    provider-neutral observability provisioning intent
├── health_observability.py generated CloudFormation materializer + fail-closed context
├── rds_snapshots.py    exact final-snapshot capture and cleanup
└── teardown.py         compatibility sweeper mechanics
```

## Canonical adoption

An application declares exact inventory; it does not subclass provider code:

```python
from agentic_harness_delivery.deployment import (
    AuthorizationContext,
    ResourceInventory,
    ResourceKind,
    ResourceRef,
    ResourceSweeper,
    TeardownEngine,
    TeardownMode,
    build_aws_cleanup_registry,
    build_teardown_plan,
)

inventory = ResourceInventory(
    application_id="claims-app",
    resources=(
        ResourceRef(
            resource_id="database",
            kind=ResourceKind.DYNAMODB_TABLE,
            name="claims-applications",
            region="us-west-2",
            retain_on_soft=True,
            config_ref="infra:applications-table",
            metadata={"guard_name": True},
        ),
        ResourceRef(
            resource_id="api",
            kind=ResourceKind.LAMBDA_FUNCTION,
            name="claims-api",
            region="us-west-2",
            depends_on=("database",),
            requires_drain=True,
            config_ref="infra:api-function",
        ),
    ),
)
plan = build_teardown_plan(inventory, TeardownMode.SOFT)
engine = TeardownEngine(build_aws_cleanup_registry(ResourceSweeper("claims")))
result = engine.execute(
    plan,
    AuthorizationContext(
        principal_ref="principal:operator",
        trace_id="trace:change-123",
        workload_ref="claims-app",
    ),
)
```

Production composes the same engine with `production_profile()` and host
adapters for Identity/Policies, Observability, Health, Config, CD, and IAM. The
ports are structural protocols, so those packages remain optional and the
dependency arrow continues to point from the host into Deployment.

Consumer demonstrates the consumer pattern in
`src/example_application/deploy/deploy/deployment_inventory.py`: Consumer owns the names, explicit
consumer-before-producer relationships, and retention matrix.
`src/example_application/deploy/deploy/deployment_lifecycle.py` composes Identity, Observability, Health,
Config, CD approval, and IAM adapters. `src/example_application/deploy/deploy/teardown.py` captures
read-only provider ownership facts, freezes them into one plan through
`prepare_hard_teardown_foundations`, and executes that exact prepared object
only after external approval. Owner lifecycle ports discovered with the
resources travel with the prepared plan, so execution cannot accidentally
substitute a different cleanup adapter or ambient credential source. The
Consumer reference adoption applies this to Evaluation: its encrypted ledger,
provider-tag proof, exact teardown plan, and discovery-time lifecycle clients
remain one owner-scoped unit. Hard teardown has no post-engine sweeper path.

Consumer's foundation creates endpoint-independent health observability
resources and explicitly records deferred canaries. The CD CLI resolves the
API/Gateway endpoints and requires `MaterializationComplete=true` before
promotion. It loads deployment-generated values from the Config capability
infrastructure-reference manifest and passes the API/Gateway endpoints, prompt
bucket, document CMK, and canary boundary into promotion. The separate consumer
stack is deleted before the retained Health evidence stack during governed
hard teardown.
Consumer resolves AgentCore active-session capacity before deploying the
Health stack: explicit positive override, applied Service Quotas value, then
AWS's exact default quota. It exports the resolved value and source into the
runtime configuration and fails closed if capacity cannot be established.

The persisted Health stack also owns one scheduled evidence collector. Consumer
passes exact canary/SLO ARNs and provider-to-component mappings; the collector
reads Synthetics runs, Application Signals budget reports, and confirmed AWS
Health impairment, then writes all three through the common scoped Health
table schema. It validates the Health-owned producer/facet policy and uses a
monotonic latest-signal condition. Runtime schedules publish reachability only;
the Runtime itself publishes liveness/readiness through Health service
semantics. The collector does not create a second health store or bypass
Health gates.
AWS Health event discovery remains wildcard-only because that API is not
resource-scopable; affected-entity lookup is restricted to the mapped service
event ARN families.

### Consumer retention matrix

| Resource class | Soft teardown | Hard teardown |
|---|---|---|
| Lambda functions, Gateway/targets, Registry/records, disposable ECR and CodeBuild | Delete | Delete |
| S3, DynamoDB, AgentCore Memory | Retain | Delete after exact discovery and dependency checks |
| IAM roles and Temporal bootstrap secrets | Retain | Delete through IAM/secret lifecycle ports |
| Optional Runtime Instances capacity providers, managed EC2/EBS/network dependencies | Retain | Delete after associated runtimes; poll provider and managed dependencies absent |
| Foundation CloudFormation stacks and generated log scopes | Retain | Delete and verify absent |
| Temporal test VPC/custom foundations | Retain | Delete through a bounded custom adapter and verify absent |
| KMS-owning stacks/keys | Retain | Last, unless immutable audit retention protects the key |

Hard mode requires an explicit operator/CD acknowledgement before read-only
destructive-scope discovery, then binds approval to the resulting plan digest.
After execution, Consumer can run the independent residual audit. Tagging API
entries are not accepted as proof of existence because their index may lag
deletion; each reported residual is confirmed through its owning service API.

## Lifecycle semantics

- Deployment order is producer before consumer.
- Teardown order is consumer before producer.
- Soft teardown omits resources marked `retain_on_soft`.
- Consumer soft teardown removes disposable build/runtime edges while retaining
  buckets, tables, memory, secrets, IAM, generated logs, custom foundations,
  CloudFormation stacks, and KMS-owned state.
- Hard teardown may reconcile exact retained CloudFormation resources.
- DynamoDB, CloudFormation, and RDS final-snapshot completion are dependency
  barriers before KMS cleanup.
- Object Lock COMPLIANCE data and its exact KMS key are preserved.
- A protected CMK in `PendingDeletion` is restored to `Enabled`; canceling key
  deletion alone leaves it disabled and is not sufficient.
- A non-protected CMK already in `PendingDeletion` is an idempotent success.
- CloudFormation retries known transient network dependencies once, only after
  EC2 confirms no ENIs or security-group references remain.
- AgentCore-managed shared ENIs use their documented release window while
  generic network dependencies retain the shorter bound.
- Plans reject duplicate ids, missing dependencies, and dependency cycles
  locally before any AWS client is built.
- Governed profiles reject a missing IAM port with the other mandatory ports
  before the first provider mutation.
- Provider adapters project native states into `ABSENT`, `CREATING`, `READY`,
  `DELETING`, or `FAILED`. Consumers use one bounded lifecycle engine instead
  of open-coded wait loops. AgentCore owner cleanup in Consumer adopts this
  engine after exact ARN/account/Region/tag ownership verification.

## Current AgentCore lifecycle scope

Deployment owns cleanup for AgentCore Memory, Gateway, and Agent Registry.
Gateway cleanup includes rules/rate limits and targets; Registry cleanup
includes all records. Runtime resources enter the same governed plan through
the Runtime owner port.

The following current AgentCore surfaces are deliberately outside this package:

- Runtime provisioning remains owned by Consumer's `example_application.deploy.deploy.runtime`
  adapter. Deployment owns the immutable lifecycle contract: platform version,
  compute type, endpoints, versions, health readiness, drains, rollback, and
  network-release evidence. A native same-Runtime platform update creates a new
  immutable version and automatically moves `DEFAULT`; plans must explicitly
  control or accept that exposure. Optional distinct-Runtime blue/green uses
  Gateway/Registry/routing target switching because endpoints are Runtime-scoped.
- Runtime Instances capacity providers are optional owner-governed resources,
  not Consumer's automatic default. When selected, Deployment inventories
  exact tags, provider-scoped Runtime versions, operator role/instance profile,
  VPC, EBS/KMS/snapshot dependencies, deletes runtimes first, polls provider
  absence, and waits for managed compute/network release.
- AgentCore Harness, Browser, and Code Interpreter are not provisioned by this
  repository. A future consumer must add a resource kind, dependency-aware
  cleaner, ownership proof, and absence waiter before claiming teardown support.
- AgentCore Payments is GA and represented by the current SDK. Consumer has no
  paid-agent use case, so payment resources remain deliberately out of scope
  rather than being invented.

Tests lock this boundary so a newly deployed surface cannot silently become an
unmanaged hard-teardown resource.

## Compatibility

Existing imports such as `CloudFormationDeployer`, `ResourceSweeper`,
`ensure_ecr_repository`, and `TeardownMode` remain available. Compatibility is
for incremental migration; new application orchestration should use
`ResourceInventory`, plan builders, lifecycle profiles, and lifecycle engines.

See [ARCHITECTURE.md](./ARCHITECTURE.md),
[BOUNDARIES.md](./BOUNDARIES.md),
[BEST_PRACTICES.md](./BEST_PRACTICES.md), and
[DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md).

## Governed lifecycle hardening

- Plan preparation is read-only and separate from execution.
- External approval binds the authenticated IAM/STS principal, plan digest,
  account, environment, application, change, and ordered resource IDs.
- Gateway rules/rate limits and targets are removed before the Gateway.
- Registry uses GA `agent-registry-control`.
- Runtime, Policies, Evaluation, Identity, Cache, routing, durable drain, and
  IAM participate through owner lifecycle ports.
- Evaluation contributes its validated account/Region-bound managed-resource
  plan as an owner inventory item. The approved custom cleaner executes it
  before Evaluation foundations; no post-engine imperative sweep is restored.
- Runtime plans bind `platformVersion` and fail closed when the installed SDK
  cannot represent it. Same-Runtime updates record immutable-version creation,
  DEFAULT auto-movement, named-endpoint promotion/rollback constraints, health
  and drain. Separate-Runtime blue/green records external
  Gateway/Registry/routing target switch and rollback.
- DynamoDB protection disablement and ElastiCache snapshot purge/retain are
  explicit approved decisions; KMS remains last.

Amazon Bedrock AgentCore Harness is a separate GA AWS managed service, not this
repository's `blueprints/` review tree. Consumer does not deploy it, so Deployment
keeps its Harness/endpoints/versions explicitly owner-out-of-scope.

## Capability preflight at mutation checkpoints

`DeploymentEngine(preflight=...)` accepts the service-neutral
`StepPreflightPort`. Resource metadata can declare `required_preflight_checks`;
the engine rejects absent or incomplete adapter composition before execution.
Required checks also require an executor implementing `execute_prepared` and
invoking its `before_mutation` callback immediately before every write.
The engine repeats capability checks at those callbacks after adapter reads,
alongside existing review and approval expiry checks. Existing inventories with
no new capability requirements keep their existing execution behavior.

AgentCore Runtime Instances resources declare the
`agentcore.runtime.capacity` requirement automatically and require explicit
`idle_runtime_session_timeout_seconds` and `max_lifetime_seconds` metadata,
bounded to 60–1,209,600 seconds with idle ≤ lifetime. They also declare an exact
`capacity_provider_id`; an optional `capacity_provider_arn` pins the full ARN.
Runtime V1/V2 remains independent from compute type.

The owner-specific
`deployment.integrations.runtime_capacity.AgentCoreRuntimeCapacityPreflight`
takes explicitly scoped Region-to-control-client mappings and an evidence sink.
It reads only the selected `GetCapacityProvider`, checks returned ID/ARN,
Region, account, READY status, and the EC2 lifecycle configuration's
`maxLifetime`, and rejects an excessive runtime lifetime
before a write. Retained resources do not cause capacity reads. The adapter
never mutates capacity providers. An adopter that deploys runtime infrastructure
inside a stack must expose that runtime's exact spec and capacity requirement
at its composed deployment checkpoint; a generic stack identifier alone cannot
establish this bound.

Evidence records the selected ARN, Region, runtime and provider maxima,
observation time, and request ID. `provider_invoked=False` labels controlled
clients; fake-read and installed-SDK-shape tests are not live certification.
Fresh capacity evidence does not replace application policies, authorizations,
release receipts, or workload health checks.

See [Runtime lifecycle constraints](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-lifecycle-settings.html)
and the owner-local runtime specification documentation.
