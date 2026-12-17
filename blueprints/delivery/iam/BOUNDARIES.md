# Boundaries

## Owns

- Provider-neutral role, typed trust/STS, boundary, owned-artifact,
  observed-state, change-plan, validation, and simulation contracts.
- Pure trust and inline-policy document builders.
- Least-privilege, PassRole, IAM escalation, and policy-evaluation edge-case
  validation.
- Deterministic desired-versus-observed planning.
- The provider protocol and injected AWS IAM/STS/Access Analyzer implementation.
- Ownership-safe role, boundary, managed/inline policy, tag, instance-profile,
  validation, simulation, attributed-session, and teardown lifecycle.
- Privacy-safe lifecycle evidence and reusable enforcement profiles.
- Optional Config, Identity, Policies, Deployment, and Observability adapters.
- Reusable IAM-only AgentCore Harness execution, caller, and network contracts.
- Separated AIGP requirement/application extension manifests, catalog
  ownership audit, consumer-declared CloudFormation role discovery, and exact
  ownership-separated desired-state JSON compilation.
- Exact CloudFormation role ownership by
  `path#Resources.LogicalId`, including duplicate/missing owner detection and
  validation that every discovered inline action is covered by a selected
  AIGP requirement or explicit application action.
- Reusable, role-neutral CI/CD delivery requirements for image build,
  supply-chain evidence, report publication, evaluation/telemetry access, and
  release verification.
- A reusable monitoring-materializer intent for the Transaction Search span
  metric filter and its CloudWatch alarm/dashboard controls.

## Depends on

- `agentic-aws` for default AWS client construction and retry ownership.
- `agentic-deployment` only for the optional console reporter and legacy
  `StepError` compatibility façade.
- boto3/botocore only behind the lazy AWS adapter.
- Python standard library.

## Must not depend on

- Application packages: `app`, `agentic`, `configs`, `deploy`, `ops`, `scripts`,
  `tools`, or `utils`.
- A concrete identity provider, policy engine, observability SDK, deployment
  topology, or application settings class.
- Consumer role names, resources, prompts, workflows, or business decisions.

Repository architecture tests enforce this import boundary.

Certification metadata may reference public integration contracts, but runtime
source must not import `agentic_harness_testing`; AWS proof is injected by the adopter.

## Does not own

- Human/user/service authentication, OBO semantics, delegation decisions, or
  runtime authorization; these belong to Identity and Policies. IAM exposes
  only the least-privilege AWS permissions and attributed STS mechanism those
  capabilities request.
- Concrete role catalogs, resource ARNs, account IDs, naming schemes, or
  feature topology; these belong to the consuming application's extension
  manifest and binding code.
- Assignment of reusable delivery requirements to concrete CodeBuild,
  pipeline, or verification roles. The consuming application owns that binding
  and any application-only actions.
- Which infrastructure files comprise an application's IAM inventory; the
  consumer declares repository-relative sources and AIGP only parses
  them.
- Infrastructure templates and stack ordering; Deployment owns those.
- Log groups, traces, dashboards, CloudTrail trails, or evidence storage;
  Observability and Deployment own those resources. IAM only describes the
  least-privilege delivery permissions that materialize them.
- Organization SCPs/RCPs, permissions-boundary policy content, or enterprise
  approval workflows.
- Whether a business action is allowed. It only validates and provisions the
  AWS permissions supplied by a consumer.
- AgentCore Harness configuration, version promotion, endpoint rollout,
  networking topology, memory/filesystem providers, or invocation behavior.
  Runtime/Orchestration owns those concerns.

## Consumed by Consumer

`src/example_application/deploy/deploy/iam.py` owns the concrete catalog and exposes an application
adapter built from public APIs:

```text
Consumer RoleSpec catalog
    -> iam_service(region, optional injected clients)
    -> IamLifecycleService(AwsIamProvider, IamProfile.production)
    -> Access Analyzer + expected pre/post simulation
    -> ownership-safe convergence
```

Consumer may extend reusable validation through hooks, but must not call
provider private members or duplicate pagination, PassRole checks, simulation
normalization, or lifecycle logic.
