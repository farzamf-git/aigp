# Best Practices

## Keep one compiled inventory

- Declare reusable action ownership by AIGP capability and bind it to
  application roles in a separate extension manifest.
- Include imperative and CloudFormation-created roles in the same inventory.
- Reject untracked roles and actions before any provider call.
- Resolve account-specific ARNs during deployment and emit them to generated
  evidence; do not commit live account values.
- Run manifest and least-privilege certification locally before any Access
  Analyzer or simulator call; live proof must use the exact compiled inventory.

For CloudFormation-managed roles, identify ownership with the exact
`repository-relative-template#Resources.LogicalId` definition source. Do not
infer ownership from a role-name wildcard. Require exactly one owner for each
declared role, require every declared role to be discovered, and reject every
inline action that is not covered by a referenced AIGP requirement or an
explicit application action.

Keep reusable delivery permission sets role-neutral. Bind CI image build,
supply-chain, report publication, evaluation/telemetry query, and CD
verification requirements to concrete application roles only in the consumer
extension. This prevents delivery permissions from drifting into runtime roles
or becoming coupled to one pipeline topology.

## Validate before every effect

Use `validate_catalog` locally and let the production lifecycle run Access
Analyzer against every identity and trust policy before mutation. Run
`SimulateCustomPolicy` before mutation and `SimulatePrincipalPolicy` after it.
Do not convert an error, security warning, missing context key, or unexpected
decision into a deployment warning.

## Declare IAM ownership explicitly

Each `RoleSpec` declares its permissions boundary, desired and owned managed
policies, owned inline-policy namespace, and owned tag prefixes. Set the
permissions boundary during `CreateRole`. Reconciliation may remove stale
artifacts only from those declared namespaces; an unrelated managed policy,
inline policy, or tag must survive convergence.

Absence of a desired boundary means preserve, never delete. Replace or remove
an observed boundary only when its exact ARN is in the owned-boundary allowlist.

## Never use wildcard `iam:PassRole`

Scope `iam:PassRole` to exact role ARNs or a deliberately bounded IAM path.
Constrain it with `iam:PassedToService` and, where the target service supports
it, `iam:AssociatedResourceArn`. Pairing wildcard PassRole with compute creation
or update permissions is a privilege-escalation path.

## Model policy-evaluation edge cases

`ForAllValues` evaluates true when its context key is absent or empty. Require
the same key with `Null: false`. Remember that explicit denies, permissions
boundaries, session policies, resource policies, and Organizations policies can
change an identity-policy result. Record boundary and Organizations simulator
details instead of reporting a flat allowed/denied boolean.

A same-account resource policy that grants an IAM user ARN can bypass that
user's permissions boundary for the resource-policy grant. Prefer role-session
principals and test the complete identity, session, boundary, resource, and
Organizations policy path.

## Simulate exact critical actions

Use `RoleSimulationPlan` for exact actions, resources, required context keys,
and expected allow/implicit-deny/explicit-deny decisions. Include:

- runtime model and tool invocation;
- exact data resources;
- exact roles allowed by PassRole;
- destructive deployment operations;
- denied cross-tenant or unrelated resources.

Simulation supplements, but does not replace, live service authorization
because some resource policies and service-specific context are not represented
completely by principal-policy simulation.

## Inject and reuse clients

Construct `AwsIamProvider` once for a deployment operation and inject IAM/STS
clients in tests. The shared `from_environment` constructor uses
`agentic-aws` retry/client ownership. Never create clients inside role loops.

Use paginators for every list and simulation operation. A first page is not a
complete policy inventory.

## Bind service trust to account and source resource

Service trust policies should include both `aws:SourceAccount` and the
service-specific `aws:SourceArn` pattern where supported. AgentCore roles bind
to the account's AgentCore resources; CodeBuild roles bind to the application's
projects. Federated trust must explicitly choose
`AssumeRoleWithWebIdentity` or `AssumeRoleWithSAML`; never emit
`sts:AssumeRole` merely because the principal type is `Federated`.

## Make SourceIdentity real

If a Gateway user quota selects `$.context.iam.sourceIdentity`, the caller must
obtain a real STS session using `SourceIdentity`. Its trust must allow and
require `sts:SetSourceIdentity`, use a non-null opaque pattern, and allow only
reviewed `sts:TagSession` keys. Downstream role trusts must also permit
`sts:SetSourceIdentity`; AWS preserves source identity through role chaining.
Use `TransitiveTagKeys` for the small approved attribution set. Never use email
or another PII value. Current STS `SourceIdentity` values are 2-64 characters;
the separate session-tag value limit is 256. For `CUSTOM_JWT`, keep workload
and user dimensions distinct: use a validated client claim (`client_id` or
`azp`) and a validated immutable subject (`sub` or `oid`).

Do not add a second SourceIdentity role chain to an AgentCore Runtime request.
Use the Runtime's native managed workload credentials for SigV4 and propagate
the opaque user, job, authority, and tenant evidence through the application
identity contract. Reserve the attributed caller role for self-hosted workloads
that do not already have an AgentCore-managed session.

## Treat AUTHENTICATE_ONLY as authentication, not authorization

AgentCore Gateway `AUTHENTICATE_ONLY` verifies SigV4 but delegates
authorization and exposes no typed IAM/OAuth caller to AgentCore Policy. Enable
it only with an authorizing request interceptor or explicit downstream
authorization. Use `AWS_IAM` or `CUSTOM_JWT` when typed native Cedar is needed.

## Separate delivery control-plane roles

Runtime roles must not manage Policy Engines, policies, Gateway associations,
rate limits, span metric filters, alarms, or dashboards. Use dedicated
SourceIdentity-attributed policy and monitoring materializer roles. Creation
must require project tags; subsequent actions must use exact resource families
and supported ownership tags. Do not apply `aws:ResourceTag` to Policy or
policy-generation children; scope them to their exact Policy Engine ARN
families. CMK-encrypted Policy Engines require `CreateGrant`, `DescribeKey`,
`Decrypt`, `GenerateDataKey`, and `ListGrants` on the exact CMK. Scope caller
grant creation, crypto, and grant inspection with
`aws:CalledVia=bedrock-agentcore.amazonaws.com`; also scope crypto and grant
inspection to the key-owning account. Keep the stricter grant-operation,
`kms:ViaService`, `EncryptionContextSubset`, non-null operation set, and
policy-engine encryption-context controls in the KMS key policy, where AWS KMS
evaluates the real grant request. Do not copy those KMS request conditions into
caller IAM: AgentCore's Forward Access Session dependency check uses
`aws:CalledVia` before that request exists.
`logs:DescribeLogGroups` necessarily uses
`Resource: "*"` because CloudWatch Logs does not support resource-level scope
for that listing operation.

## Scope AgentCore OBO exactly

Grant `GetWorkloadAccessTokenForJWT` only to the exact workload identity
directory and workload identity. Grant `GetResourceOauth2Token` to all four
resources AWS evaluates: directory, workload identity, Token Vault, and OAuth
provider. AgentCore Harness OAuth tools also require
`secretsmanager:GetSecretValue` on the exact AgentCore-managed provider secret.
Do not grant
`GetWorkloadAccessTokenForUserId` unless a separately reviewed use case requires
that impersonation-like path.

Managed Runtime/Harness JWT ingress propagates the WAT; application code adopts
it without reminting. Self-hosted execution explicitly performs
`GetWorkloadAccessTokenForJWT`.

## Treat AgentCore Harness as Runtime-backed

Pair each Harness control/data permission with its documented Runtime action.
Separate create/list resources from Harness and endpoint mutation/invocation.
Use exact Harness source-ARN trust, exact OAuth/provider-secret resources, and
image-pull permissions appropriate to the selected network and image owner:

- public managed images use ECR Public authorization;
- managed images in VPC mode use the bounded AWS-managed private repository
  with `BatchCheckLayerAvailability`, `BatchGetImage`, and
  `GetDownloadUrlForLayer`;
- customer private images use their exact repository with `BatchGetImage` and
  `GetDownloadUrlForLayer`.

For customer-provided Memory, grant the execution role only event creation,
event deletion/read/list, and semantic record retrieval. Do not infer
record-management actions. The deployment principal receives `GetMemory` on
the exact configured Memory ARN because Harness create/update performs that
underlying check. Only a profile that owns managed Memory lifecycle receives
`CreateMemory`, `UpdateMemory`, and `DeleteMemory`. Harness, endpoint, and
Memory tagging uses a separate exact-resource statement so the dependent
`TagResource` permission does not become wildcard access. When tags must be
applied in `CreateHarness`, supply bounded Harness/Runtime/Memory creation ARN
patterns; after creation, converge tags against the exact adopted ARNs.

Apply VPC conditions to the underlying Runtime actions. Immutable Harness
versions and named endpoint promotion belong to Runtime/Orchestration, not IAM.
JWT ingress can preserve per-user downstream identity; current SigV4 Harness
ingress cannot. CloudTrail capture is automatic service behavior, so the
execution role receives no CloudTrail write permission.

## Govern outbound web identity federation

Check readiness with `iam:GetOutboundWebIdentityFederationInfo`, allowlist exact
audiences, and grant `sts:GetWebIdentityToken`. Grant
`sts:TagGetWebIdentityToken` when tags are used. Current SDK limits are 1-10
audiences, 60-3600 seconds, RS256 or ES384, and at most 50 tags.

## Keep runtime identity separate

IAM roles identify AWS workloads and constrain AWS APIs. `agentic-identity`
owns human/service authentication, delegation, OBO, and run authority. Pass
only opaque source identity and approved session tags into STS and telemetry;
never use email, tokens, authorization headers, or raw principal IDs as tags.

## Keep observability duties separate

Use separate emit, query, audit, and approval-gated unmask roles. Wildcard
resources are accepted only when the AWS API cannot support resource-level
scoping, and the requirement must document that limitation or use a service
condition such as `cloudwatch:namespace`.

The delivery principal that materializes Gateway throttle monitoring owns
`logs:PutMetricFilter`, `logs:DeleteMetricFilter`, and
`logs:DescribeMetricFilters` scoped to the AgentCore Transaction Search
`aws/spans` log group, using the IAM log-group ARN form ending in `:*`. That
same delivery role owns the bounded alarm and dashboard mutation actions.
Runtime emit/query roles never receive monitoring control-plane mutation.

## Treat instance-profile conflicts as errors

An instance profile may contain one role. If a same-name profile already holds
a different role, fail closed and remediate it; do not interpret
`LimitExceeded` as proof that the desired role is attached.

## Make deletion explicit

Catalog deletion planning is disabled by default. Teardown must remove the role
from instance profiles and detach all inline and managed policies before
deleting it. Keep deletion idempotent for resources that are already absent.

## Keep the application catalog concrete

The application should centralize its role names, trust principals, and exact
resource bindings, then pass `RoleSpec` values to AIGP. Do not put
application names, ARNs, business conditions, or feature topology into the
reusable package.

Declare application-owned CloudFormation source globs in the consumer
extension rather than copying template permissions into a second hand-written
catalog. Compile the inventory before mutation and fail when a declared source
is empty or invalid. Treat the generated JSON as build evidence: it may contain
account-resolved desired state and must not become a committed environment
configuration file.
