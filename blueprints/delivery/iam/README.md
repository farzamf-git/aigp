# agentic-iam

Reusable deploy-time IAM governance for agentic platforms. AIGP owns
portable role contracts, deterministic plan/diff, least-privilege validation,
AWS provider behavior, policy simulation evidence, and governed lifecycle
operations. Applications own concrete role names, resource ARNs, trust
bindings, and business topology.

> **Target (plan BLD-1, BLD-4):** IAM analysis in Build's CI uses IAM Access Analyzer (`ValidatePolicy`, custom checks against the hub's denied actions, external and unused access analyzers), and the IAM Review agent explains the findings. The permissions boundary and the blocking checks run in both editions; advisory findings are report-only in demo and blocking in prod. Model calls go through the Gateway, so the `bedrock:InvokeModel` grant in the example below is illustrative only. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

It complements `agentic-identity`: IAM provisions and constrains AWS workload
principals; Identity authenticates callers and propagates runtime authority.

## What it does

- Defines application-neutral role, typed STS trust/assumption, permissions
  boundary, owned policy/tag, snapshot, diff, finding, and simulation contracts.
- Validates least privilege before mutation, including bounded
  `iam:PassRole`, IAM policy-mutation escalation, and `ForAllValues` missing-key
  evaluation traps.
- Runs IAM Access Analyzer and expected pre-mutation custom-policy simulation,
  converges only explicitly owned IAM artifacts, then runs post-mutation
  principal simulation.
- Issues attributed STS sessions with opaque `SourceIdentity`, allowlisted
  session tags, and transitive tag keys for role chains.
- Provides a delivery-only AgentCore Policy/Gateway governance role for tagged
  Policy Engine lifecycle, exact policy/rate-limit management, association
  updates, rollout probes, and encryption-context-bound CMK access.
- Provides current-GA Amazon Bedrock AgentCore Harness execution-role,
  paired caller-action, endpoint/version, Identity/OAuth, image-pull, and
  Runtime-network guardrail contracts without owning Harness deployment.
- Plans desired-versus-observed changes, then applies them through injected,
  paginated IAM, STS, and Access Analyzer clients with sanitized failures.
- Emits content-free evidence and composes with Config, Identity, Policies,
  Deployment, and Observability without importing application code.
- Provides a plan-only local profile, a secure standard profile, and a
  simulation-required production profile plus compatibility exports.
- Loads separated reusable-requirement and consumer-extension YAML, rejects
  untracked Python-managed roles/actions before mutation, discovers every IAM
  role in consumer-declared CloudFormation sources, matches each role by exact
  `definition_source`, rejects duplicate/missing ownership and unowned inline
  actions, and compiles exact, ownership-separated desired-state JSON.
- Ships the authoritative reusable requirement YAML inside the Delivery SDK;
  independent consumers compose it through
  `load_packaged_iam_manifest(application_extension_path)` without locating
  AIGP repository source.
- Publishes reusable delivery requirements for CI image/supply-chain/report
  operations, managed evaluation and telemetry queries, and CD release
  verification without assigning them to application roles.

## Certification

`certification/manifest.json` registers local contract/plan and least-privilege
proofs plus consumer-owned edges to Deployment, Identity, Policies, and
Observability. AWS simulation and Access Analyzer remain explicit provider-live
probes supplied by the adopting application.

## Ownership-based structure

```text
agentic_harness_delivery.iam/
├── contracts/       role, snapshot, finding, plan and simulation models
├── documents/       pure trust and identity-policy builders
├── validation/      least-privilege and evaluation-edge-case checks
├── planning/        deterministic desired-versus-observed diff
├── providers/       provider protocol and injected AWS IAM/STS adapter
├── lifecycle/       validate -> plan -> apply/simulate/delete service
├── evidence/        privacy-safe operation evidence
├── integrations/    Config, Identity, Policies, Deployment, Observability
├── manifest/        requirement/source loader, ownership audit, JSON compiler
├── profiles/        local, standard and production controls
└── compatibility/   legacy procedural function façade
```

## Public API

| Area | Primary APIs |
| --- | --- |
| Contracts | `RoleSpec`, `TrustPrincipalType`, `TrustAction`, `TrustCondition`, boundary/owned-artifact fields, `RoleSnapshot`, `IamPlan`, validation and simulation contracts |
| Documents | `trust_policy`, `inline_policy`, `inline_policy_name`, `actions_of` |
| Validation | `validate_role`, `validate_catalog`, `PRIVILEGE_ESCALATION_ACTIONS` |
| Planning | `plan_role`, `plan_catalog`, `simulation_plan_for_role` |
| Providers | `IamProvider`, `AwsIamProvider` |
| Lifecycle | `IamLifecycleService`, `IamOperationResult` |
| Evidence | `IamOperationEvidence`, `IamOperationStatus` |
| Profiles | `IamProfile.local`, `IamProfile.standard`, `IamProfile.production` |
| Integrations | `DeploymentConsoleReporter`, `IdentitySessionEvidence`, `assume_role_request_from_identity`, `IamValidationHook`, `agentcore_policy_management_role`, AgentCore Harness IAM requirement builders, observability role requirements, and reusable CI/CD delivery requirements |
| Manifest | `load_packaged_iam_manifest`, `load_iam_manifest`, `audit_role_catalog`, `compiled_manifest_document` |

The root package is the stable public surface. Ownership-package imports are
also supported when a consumer wants only contracts or pure validation.

## Basic use

```python
from agentic_harness_delivery.iam import (
    AwsIamProvider,
    IamLifecycleService,
    IamProfile,
    RoleSpec,
    simulation_plan_for_role,
)

role = RoleSpec(
    name="support-agent-runtime",
    assumed_by="bedrock-agentcore.amazonaws.com",
    description="Execution role for the support runtime",
    policy_statements=[
        {
            "Sid": "InvokeConfiguredModel",
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel"],
            "Resource": model_profile_arn,
        }
    ],
)

service = IamLifecycleService(
    AwsIamProvider.from_environment("us-west-2"),
    profile=IamProfile.production(),
)
plan = service.plan_role(role)
result = service.apply_role(role, simulation_plan=simulation_plan_for_role(role))
```

An independent application should load the package-owned requirements and add
only its own role bindings:

```python
from pathlib import Path

from agentic_harness_delivery.iam import load_packaged_iam_manifest

manifest = load_packaged_iam_manifest(Path("configs/iam/application-extension.yaml"))
```

Passing no path returns the reusable requirements with an empty application
role inventory. `load_iam_manifest(harness_path, application_path)` remains
available for tools that intentionally supply both documents.

No AWS client is created when contracts, validation, or planning with supplied
snapshots are imported. Tests can inject clients directly:

```python
provider = AwsIamProvider(
    iam_client=fake_iam,
    sts_client=fake_sts,
    access_analyzer_client=fake_access_analyzer,
)
```

## Consumer adoption

`src/example_application/deploy/deploy/iam.py` contains only the Consumer role catalog, concrete
resource bindings, and config-derived topology. Its `iam_service(...)` function
constructs the public `AwsIamProvider` and production `IamLifecycleService`; create,
resolve, instance-profile, managed-policy, and delete operations delegate to
that service. Consumer supplies AgentCore and CodeBuild source-ARN trust
patterns, exact OBO resources, optional permissions-boundary ARN, and expected
simulation plans. OIDC Gateway quotas use distinct validated client and user
claims; an IAM
`sourceIdentity` quota is rejected unless a catalog-owned caller role proves
`sts:SetSourceIdentity`.

Reusable action ownership is declared in
`blueprints/delivery/iam/manifests/harness-permissions.yaml`; Consumer role
bindings and its repository-relative CloudFormation role sources are declared
in `src/example_application/configs/iam/consumer-extension.yaml`. Before mutation, Consumer verifies
every resolved Python-managed role/action has a visible ownership path and
that every declared infrastructure source can be parsed. A CloudFormation role
is owned only when its extension entry names the exact
`path#Resources.LogicalId`; wildcard role names do not substitute for source
ownership. Every discovered inline action must match a selected AIGP
requirement or an explicit application action. The generated JSON is
split into `blueprints.permission_requirements`,
`consumer.python_roles`, and `consumer.cloudformation_roles`; the last section
contains exact trust, managed-policy, inline-policy, and action evidence
discovered from all Consumer CloudFormation templates.

`manifests/deploy-time/` holds the deploy-time permissions per CloudFormation
resource type (`AWS.<Service>.<Type>.yaml`): the registry handler permissions
(`describe-type`, without key actions: those are the consumer's KMS matrix),
the schema digest, the type's AWS documentation page (`doc`) and `overlay`
entries for what the registry omits, each with evidence; `action-names.yaml`
maps registry spellings to IAM actions. They are application-neutral; a
consumer's deploying roles cover them less reasoned exclusions (AIGP:
`apps/console/infra/tools/permissions.py`, `tests/unit/test_deploy_coverage.py`).

The same file's `run_time_permissions` records, per resource type (and, for a
Gateway target, per target kind and outbound credential type), the AWS
permission page and section and the requirement ref the type's run-time role
needs, with the property that names the resource it acts on.
`load_run_time_permissions` and `run_time_needs` resolve them for one resolved
resource; a consumer's role catalog says which role is a type's run-time role
(`runtime_for`). Record a type here before its first deploy.

The AgentCore Harness integration is IAM-only:
`agentcore_harness_execution_role` describes exact execution permissions and
trust, `agentcore_harness_caller_requirements` pairs Harness APIs with required
Runtime/Memory actions and Harness/endpoint resources, and
`agentcore_runtime_network_guardrails` constrains the underlying Runtime VPC
configuration. Runtime/Orchestration still owns Harness creation, versions,
endpoints, provider profiles, and invocation.

Harness Memory permissions are profile-specific: customer Memory execution is
limited to event and retrieval APIs; managed Memory lifecycle is opt-in; and
the caller's underlying `GetMemory` permission is scoped to the configured
Memory ARN. Managed VPC images and customer private images use separate ECR
repository inputs so their documented pull-action sets cannot be conflated.

Gateway throttle alarms use a CloudWatch Logs metric filter on AgentCore
Transaction Search's `aws/spans` log group. The reusable
`monitoring_materializer_role_requirement` keeps
`logs:PutMetricFilter`/`DeleteMetricFilter`, alarm mutation, and dashboard
mutation on a delivery principal. Consumer exposes its concrete refs through
`example_application.deploy.deploy.iam.monitoring_materializer_requirement`; runtime roles do not
receive those permissions.

The reusable package contains no consumer resource name, settings import,
business rule, source path, or account-specific ARN. Source selection and
concrete role bindings remain in the Consumer composition root.

## Compatibility

The existing `create_role`, `create_all`, `resolve_role_arn`, `delete_role`,
instance-profile, managed-policy, and rendering functions remain available from
the package root. New code should prefer
`IamLifecycleService`.

## Dependencies

- `agentic-aws` for explicit, cached AWS client construction.
- `agentic-deployment` only for the optional console reporter and legacy
  `StepError` façade.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[BEST_PRACTICES.md](BEST_PRACTICES.md), [BOUNDARIES.md](BOUNDARIES.md), and
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md).
