# Architecture

## Ownership model

```text
Application
  owns names, regions, topology, retention, templates, operator UX
      |
      v
ResourceInventory --dependency graph--> immutable plan --SHA-256--> plan digest
      |                                     |
      |                                     +--> CD approval
      v
Lifecycle engine
  |-- Identity/Policies authorization
  |-- Config reference resolution
  |-- Health drain/readiness
  |-- Observability lifecycle evidence
  |-- IAM lifecycle port
  `-- provider cleanup/provisioning adapter
                                             |
                                             v
                                      exact AWS resource
```

The integration arrows are ports. Deployment does not import Identity,
Policies, Observability, Health, Config, CD, or IAM implementations.

The application-neutral certification manifest lives outside `src/`. Testing
loads it as data, proves local lifecycle invariants, and invokes provider
behavior only through Deployment's public plans and ports.

Inventory and plan metadata are recursively frozen JSON. The digest serializer
rejects arbitrary Python objects and non-finite numbers.

## Package map

```text
contracts
  ResourceRef / ResourceInventory
  DeploymentPlan / TeardownPlan / PlanStep
  StepResult / PlanResult / LifecycleEvidence
        |
        v
planning
  DependencyGraph -> build_deployment_plan / build_teardown_plan
                  -> plan_digest / inventory diff
        |
        v
lifecycle
  DeploymentEngine / TeardownEngine
  ReconciliationEngine / RollbackEngine
  ResourceLifecycleEngine
    create -> stabilize -> use -> delete -> verify absent
        |
        +---------------- integrations (ports only)
        |
        v
cleanup
  CleanerRegistry -> AWS service adapters
                  -> retained-resource reconciler
                  -> ownership guard
```

`provisioning/` presents ownership-based paths for the existing CloudFormation,
ECR, and CodeBuild engines. The old flat modules and `compatibility.py` preserve
imports while consumers migrate.

## Dependency ordering

`ResourceRef.depends_on` describes the normal runtime/deployment dependency:

```text
API depends on Table

deployment: Table -> API
teardown:   API   -> Table
```

The graph is stable for unrelated peers and rejects missing dependencies and
cycles. A soft plan removes `retain_on_soft=False` resources only. A hard plan
contains every declared resource.

## Governed execution

Before provider mutation, a governed profile verifies:

1. Identity/Policies authorizer is not the local allow-all adapter.
2. Observability evidence sink is not the null adapter.
3. Health drain integration is present.
4. Generated Config references can be resolved.
5. CD approves the canonical immutable plan digest.
6. IAM resources use the IAM lifecycle port rather than Deployment-owned policy
   semantics.
7. The IAM port itself is present, even if an earlier non-IAM step would execute
   first.

For every step, authorization precedes Config resolution, ownership checking,
drain, and provider access. Success, failure, and authorization denial produce a
content-free evidence envelope containing the plan digest, opaque principal,
trace, resource, action, and status.

## AWS cleanup composition

`cleanup/aws/` separates service-family ownership:

- `containers`: ECR repositories.
- `compute`: CodeBuild projects and Lambda functions.
- `data`: S3, DynamoDB, SQS, and Secrets Manager.
- `agentcore`: Memory, Gateway, and Registry.
- `observability`: CloudWatch alarms, dashboards, and log groups.
- `identity`: IAM roles and Signer profiles.
- `cloudformation`: stack deletion and retained-resource reconciliation.

The registry can be overridden by a consumer for a custom resource kind or for
application-specific safety, without changing the lifecycle engine.

Retained-resource adapters treat provider tags as mutation authorization.
Application-neutral ownership proof recognizes `application`, `project`,
`workload`, and CloudFormation stack keys, then requires the selected value to
contain the consumer's guard token. A matching resource name alone is not
provider ownership proof.

Provider-specific adapters normalize asynchronous states through
`ResourceLifecyclePort`. The shared engine owns timeout, backoff, terminal
failure handling, request-ID collection, and absence verification; the adapter
owns SDK calls and native-to-normalized state mapping. Consumer's AgentCore
owner adapter uses this path only after its immutable ownership proof succeeds.

### AgentCore deletion protocol

```text
read-only capture
  Get Gateway/Registry + tags
             |
             v
approved ResourceRef metadata
             |
             v
re-read and compare ownership facts
             |
      +------+------+
      |             |
 Gateway          Registry
 list ALL targets list ALL registryRecords
 wait pending auth delete every record
 delete targets    poll records absent
 poll targets none delete registry
 delete gateway    poll GetRegistry -> not found
 poll GetGateway -> not found
```

Hard-mode timeout, ownership drift, malformed responses, or provider failures
stop the plan. They are never converted to successful partial teardown.

## Retained resources and RDS

Hard stack teardown inventories exact CloudFormation physical resources before
deletion. Supported retained data is reconciled before KMS. RDS snapshot logic:

1. Capture exact source DBs and their manual-snapshot baselines.
2. Delete and independently confirm the stack is absent.
3. Require exactly one newly created, ownership-proven final snapshot.
4. Delete it and wait for absence.
5. Reconcile other retained resources.
6. Schedule unprotected KMS keys last.

Ambiguity or incomplete asynchronous deletion stops the plan. COMPLIANCE-locked
objects and their encryption key remain.

## Consumer adoption

```text
src/example_application/deploy/deploy/deployment_inventory.py
  concrete Consumer inventory and ordering
             |
             v
src/example_application/deploy/deploy/teardown.py
  public adapters + operator narration
             |
             v
agentic_harness_delivery.deployment planning/lifecycle/cleanup
```

Consumer can replace its local profile with production ports without changing
inventory or AWS cleanup mechanics.

The reference adoption now always composes governed ports. Hard teardown
captures retained memory IDs and generated-log scopes before approval, then
places data stores, IAM roles, Temporal test networking, all foundation stacks,
and KMS-last ordering in the same plan.

Health observability materialization preserves provider semantics:
Application Signals availability uses a fault-rate ceiling comparator, and the
Synthetics execution role isolates the unavoidable wildcard
`s3:ListAllMyBuckets` action from bucket-scoped `GetBucketLocation` and
artifact-prefix-scoped `GetObject`/`PutObject`. Its CMK permission is limited
to `GenerateDataKey`, `Decrypt`, and `DescribeKey` through regional S3 with the
exact artifact bucket/prefix encryption context.

The generic CloudFormation deployer accepts a reviewed service-role ARN and
passes it as `RoleARN` to both `UpdateStack` and `CreateChangeSet`. In Consumer,
promotion CodeBuild can mutate only the exact generated
health-observability stack/change set and can pass only its dedicated
CloudFormation role:

```text
CodeBuild promotion role
  ├─ exact health stack/change-set CloudFormation APIs
  └─ iam:PassRole -> health-observability CFN role
                         |
                         +─ tagged SLO create + scoped SLO lifecycle
                         +─ scoped Synthetics canary lifecycle
                         +─ boundary-capped canary IAM role/log/EventBridge resources
                         └─ optional OAM link lifecycle
```

The SLO projection renders an explicit CloudWatch statistic and evaluation
period. The OAM projection accepts the actual deployment account in its
materialization context and rejects source-account drift before CloudFormation.
Consumer resolves AgentCore session capacity separately through the Health
deployment adapter using the applied account quota first and AWS's exact
default quota second.

The generated canary role carries the dedicated Health permissions boundary
created by the Consumer prerequisites stack. The CloudFormation role can create
or mutate only boundary-attached, ownership-tagged roles and can pass them only
to Lambda/Synthetics.

Consumer's explicit retention policy is:

```text
soft delete
  Lambda / Gateway+targets / Registry+records / disposable ECR+CodeBuild

soft retain, hard delete
  S3 / DynamoDB / Memory / IAM / secrets / generated logs /
  foundation stacks / Temporal test network

always last in hard mode
  KMS-owning stacks and keys, except keys protected by immutable audit retention
```

## AgentCore lifecycle ownership

```text
AIGP Deployment
  Memory / Gateway + rules + targets / Registry + records
  immutable Runtime platform/compute/cutover/teardown plan

Consumer Runtime deployment owner
  example_application.deploy.deploy.runtime:
    Runtime creation / default endpoint / versions / toolkit artifacts
  example_application.deploy.deploy.promote:
    named blue-green Runtime endpoints

Optional Runtime Instances owner profile
  capacity provider / provider-scoped Runtime versions /
  operator IAM role + instance profile / VPC + EBS + KMS dependencies /
  managed EC2-EBS-network release

Not deployed by Consumer
  AgentCore Harness / Browser / Code Interpreter / Payments
```

A newly adopted AgentCore service must not be added to Consumer deployment
without an explicit owner, resource contract, dependency order, ownership proof,
absence waiter, and local tests.

## Hardened teardown flow

```text
Config manifest + authenticated principal
              |
              v
read-only owner inventories -> immutable plan/digest
              |
              v
external change approval for exact scope
              |
              v
authorize -> withdraw routing -> drain sessions -> zero in-flight
              |
              v
owner lifecycle ports / Gateway / Registry -> absence and ENI barriers
              |
              v
stateful purge-or-retain decisions -> KMS last
              |
              v
owning-service residual audit -> active / retained / pending / terminal / unknown
```

Gateway includes paginated rules/rate limits and targets. Registry uses
`agent-registry-control`. Runtime endpoints/versions, Policy resources,
Evaluation resources, Identity workload/credential providers, and ElastiCache
backups remain owned by their capabilities and enter the same plan through ports.

The GA Amazon Bedrock AgentCore Harness managed service is distinct from these
repository AIGP packages. Its current SDK endpoints/versions are tested as
an explicit out-of-scope owner because Consumer creates none of those AWS
resources.

Runtime V2 is an immutable platform contract. Migration creates a distinct
Runtime, waits for snapshot and `/ping` readiness, validates the V2 container
protocol, cuts over an endpoint, preserves the old Runtime for rollback, then
withdraws routing, drains sessions and in-flight work, and removes the old
topology. SDKs without `platformVersion` fail before provider access.

Runtime Instances capacity providers are deleted only after paginated
provider-scoped Runtime versions are absent. AgentCore-managed EC2, EBS, launch
template, Auto Scaling, EventBridge, and ENI cleanup is a dependency barrier
before VPC, IAM, or KMS removal.

CloudFormation network-stack retries are deliberately narrower than the normal
delete waiter. The first delete may end in `DELETE_FAILED` when a managed
service is still releasing an ENI. Deployment reads the exact failed children,
accepts only subnet/security-group failures, waits until EC2 reports no
dependent ENIs or group references, and performs one retry. It never retries an
unknown failure class. Generic dependencies retain a short bound; EC2-confirmed
AgentCore-managed `agentic_ai` interfaces use the documented provider window of
up to eight hours and are never force-detached.

Retained-resource reconciliation supports generated physical names by replacing
the application-name guard with exact service tag proof for that approved stack
child. KMS handling is state-aware: protected compliance keys are restored to
`Enabled`, non-protected keys are scheduled last, and an already scheduled key
is idempotent.

The final audit is read-only and separate from mutation. Consumer exposes it
through `example_application.scripts.tools.teardown_all --audit --all-regions`; it queries owning
service APIs and writes deterministic JSON when `--audit-output` is supplied.
`ACTIVE` and `UNKNOWN` findings block a clean claim. `RETAINED`,
`PENDING_DELETION`, and provider terminal metadata remain visible without being
misrepresented as live infrastructure. Regional resources are scanned in each
enabled Region, while account-global APIs such as CloudWatch dashboards, S3,
and IAM are evaluated once.

## Health observability materialization

```text
Health-owned specs
      |
Consumer translation + exact endpoint/VPC/artifact references
      |
Deployment-owned ObservabilityDeploymentSpec
      |
HealthObservabilityMaterializer
      +-- Application Signals SLO resources
      +-- private CloudWatch Synthetics canaries + least-privilege role
      +-- optional OAM source link
      +-- CloudTrail/EventBridge mutation detection log

Consumer evidence target map + exact source ARNs
      |
Health stack scheduled collector
      +-- GetCanaryRuns
      +-- BatchGetServiceLevelObjectiveBudgetReport
      +-- DescribeEvents / confirmed IMPAIRED entities
      |
      +-- producer/facet validation
      +-- monotonic scoped HealthStore -> unified fleet/routing/CD gates
```

The collector records external Runtime reachability only. Runtime-self
liveness/readiness remains owned by `RuntimeHealthResponder` through the
Health service contract.

`DescribeEvents` uses the service-required wildcard resource. The subsequent
`DescribeAffectedEntities` permission is limited to the exact AWS Health
service event ARN families declared by the application mapping.

The materializer is generic and imports neither Health nor Consumer. A
foundation deployment may set `require_complete=false` only while endpoint
references do not yet exist; outputs make the deferred count visible. The CD
entrypoint always uses `require_complete=true` and blocks promotion if any
enabled intent remains unresolved. Hard teardown orders the generated
observability stack before the Health evidence stack.
