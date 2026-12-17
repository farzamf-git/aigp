# Best Practices

## Declare inventory before writing orchestration

Keep exact names and dependencies in the consuming application. Build plans
locally and inspect their digest before any AWS mutation. Never discover
destructive scope from an unrestricted account-wide prefix.

Plan metadata must be JSON-only and recursively immutable. Do not use object
representations, callbacks, datetime objects, or mutable nested dictionaries as
approval inputs.

Keep certification local-first: validate plans, ordering, digests, and guarded
teardown with fakes before binding a minimal provider-live adapter.

## Use governed profiles for shared environments

Production and hard teardown must inject:

- Identity/Policies authorization for the exact action and resource.
- Config resolution for generated infrastructure references.
- Health drain/readiness for stateful or serving resources.
- Observability evidence with opaque principal and trace references.
- CD approval of the immutable plan digest.
- IAM lifecycle operations through the IAM capability.

The local profile is for tests and isolated development only.

## Model dependencies, not imperative ordering

If an API consumes a table, declare `api.depends_on=("table",)`. The planner
derives producer-before-consumer deployment and consumer-before-producer
teardown. Do not copy ordering loops into every application.

## Make soft teardown the default

Mark expensive or stateful foundations `retain_on_soft=True`. Require explicit,
separately authorized hard teardown for databases, networks, clusters, retained
audit stores, and KMS.

## Fail before provider access

Validate ids, dependencies, profile ports, authorization, Config references,
ownership, and CD approval before constructing a boto3 client. Keep boto3
imports lazy and reuse clients within an operation.

## Keep evidence content-free

Record plan digest, opaque principal/workload/resource references, trace id,
action, and status. Do not put credentials, tokens, raw principal identifiers,
document content, or template secrets in lifecycle evidence.

## Treat asynchronous deletion as a dependency barrier

Wait for DynamoDB tables, CloudFormation stacks, and RDS snapshots to be absent
before touching dependent KMS keys. In hard teardown, incomplete deletion is a
failure, not a warning.

Map provider states into the shared `ResourceLifecycleEngine` rather than
writing application-specific polling loops. Keep SDK operations in a narrow
port, use bounded backoff, retain request IDs, fail on terminal provider states,
and require an explicit `ABSENT` observation before dependent deletion.

For AgentCore Gateway and Registry, paginate every child collection, wait for
pending authorization states to settle, delete all children, verify zero
children across all pages, delete the parent, and poll `Get` until
`ResourceNotFoundException`.

## Bind opaque IDs to provider ownership

Before approving a plan containing a Gateway or Registry ID, capture its current
name, ARN, account, Region, and tags. Re-read and compare those values
immediately before mutation. A changed or incomplete proof invalidates the
approval.

## Preserve immutable retention

Do not disable Object Lock COMPLIANCE or schedule its encryption key for
deletion. Report both the retained bucket and protected key as deliberate
preservation.

Verify the protected key state. If it is pending deletion, cancel deletion and
then enable it: AWS leaves a cancellation-restored key disabled. Treat an
inaccessible retained key as a teardown failure because immutable evidence
would become unreadable.

## Verify residuals through owning services

Run a post-teardown read-only audit across every enabled Region and global
services. Classify findings as active, retained, pending deletion, terminal
metadata, or unknown. Any active or unknown finding blocks a clean teardown
claim.

Do not use Resource Groups Tagging API results as deletion proof. Its index can
outlive a deleted resource. Use it only to identify candidates, then confirm
each candidate through CloudFormation, EC2, KMS, S3, AgentCore, or the relevant
owning service.

Generated CloudFormation physical names do not always contain an application
prefix. For those exact approved children, require provider tags proving
application/project/workload/stack ownership before deletion. Standardize one
of those keys across every consumer-created resource and require its value to
contain the configured guard token. Never disable both the name guard and
ownership proof.

## Retry only proven transient dependencies

CloudFormation may report `DELETE_FAILED` while AgentCore or Lambda releases
requester-managed ENIs. A retry is safe only when:

- every failed child is a supported transient network resource;
- exact subnet ENIs and security-group ENI/rule references are absent; and
- the retry is bounded and performed once.

AgentCore Runtime ENIs are shared across agents using the same
subnet/security-group tuple and may remain for up to eight hours after the last
agent is deleted. Detect them from EC2's `agentic_ai` interface type or the
`AmazonBedrockAgentCoreManaged=true` tag, retain the shorter timeout for other
network dependencies, and never detach a service-managed ENI manually.

Unknown failed resource types remain terminal and require a new inspection and
approval.

## Keep IAM semantics in IAM

Deployment coordinates lifecycle but does not decide role trust, statements, or
least privilege. Inject `IamLifecyclePort` for governed IAM deletion.
The port is a profile precondition, not a check deferred until an IAM step.

## Keep one destructive control path

A hard teardown must not run direct sweeper calls after the engine. Include
retained stores, generated logs, custom test networks, IAM, foundation stacks,
and KMS in one inventory and one approved digest.

## Override adapters, not engines

Register an application-specific `ResourceCleaner` when special provider safety
is needed. Keep planning, authorization, evidence, and result behavior in the
shared engine.

## Use compatibility as a migration aid

`ResourceSweeper` and flat imports remain stable, but new orchestration should
use inventory, plan builders, profiles, and lifecycle engines. Never call a
private compatibility method from application code.

## Bind destructive sub-actions

Authorize DynamoDB deletion-protection disablement separately. Inventory every
ElastiCache snapshot and bind `purge` or `retain` into the plan. Require routing
withdrawal, durable-session drain, and a zero-in-flight barrier for serving
resources. Use adaptive SDK retries and service-specific polling, record AWS
request IDs for CloudTrail joins, and keep KMS as the final hard-failure
boundary.

## Treat Runtime platform and compute as immutable choices

Pin an SDK model that represents the requested `platformVersion`. Never
silently omit it. `UpdateAgentRuntime` creates a new immutable version and
automatically moves `DEFAULT`, so fail closed unless the traffic boundary
explicitly accepts that movement or serving traffic is pinned to a named
endpoint with controlled promotion and rollback. For a distinct-Runtime
blue/green strategy, switch Gateway/Registry/routing targets; do not claim an
endpoint can move between Runtime IDs.

Use Runtime Instances only for workloads that justify sustained, multi-day,
shared, persistent, or specialized hardware. Paginate every capacity-provider
association, delete associated Runtime versions first, and wait for
AgentCore-managed EC2/EBS/network cleanup before dependent teardown.

## Materialize health observability before promotion

Materialize enabled Health intent through the generic Deployment adapter.
Foundation deployment may expose endpoint-bound canaries as deferred, but CD
must require complete Application Signals/Synthetics/OAM/CloudTrail
materialization. Keep the generated observability consumer stack ahead of the
retained Health evidence stack in hard-teardown order.

Give CloudFormation a dedicated service role for this generated stack.
CodeBuild should hold only exact stack/change-set permissions plus
`iam:PassRole` for that one role; it should not mutate SLOs, canaries, logging,
or OAM directly. Isolate create APIs that require `Resource: "*"` and constrain
them with mandatory request tags while keeping lifecycle actions ARN-scoped.
Cap generated canary roles with a dedicated pre-created permissions boundary.
Require the exact boundary plus mandatory ownership request tags on role
creation, ownership resource tags on mutation and `PassRole`, and constrain
passing to Lambda/Synthetics.

For Application Signals availability, use the documented fault-rate ceiling
comparison rather than treating availability as a minimum raw metric. For
latency, render an explicit CloudWatch statistic and 60-900 second evaluation
period; default reusable latency intent to `p99` over 60 seconds. For OAM,
include the actual STS deployment account in the materialization context and
fail before CloudFormation when it differs from the declared source account.
For
Synthetics, keep `s3:ListAllMyBuckets` in its own wildcard statement while
scoping bucket-location and artifact reads/writes to the exact bucket/prefix.
For SSE-KMS artifacts, grant only `GenerateDataKey`, `Decrypt`, and
`DescribeKey`, constrain `kms:ViaService` to regional S3, and constrain the S3
encryption context to the exact bucket and artifact prefix.
Pin the newest reviewed supported Synthetics runtime in the target Region and
use the `@aws/synthetics-puppeteer`/`@aws/synthetics-logger` namespaces on
runtime 13.1 and later.

Pin the CloudWatch agent/collector to a reviewed version tag or image digest in
the reusable deployment config, and make the application adopt it explicitly.
Reject `latest` and untagged image references. Upgrade only with focused
collector startup, ADOT export, Application Signals identity, and rollback
tests.
