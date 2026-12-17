# Architecture

## Canonical permission inventory

```text
AIGP requirements YAML
  identity / runtime / memory / policies / observability / ...
                         │
Consumer extension YAML ── role bindings + owned CloudFormation source globs
                         │
                         ▼
IAM manifest compiler
  ├─ audit resolved RoleSpec roles/actions before mutation
  ├─ discover every AWS::IAM::Role in declared infrastructure sources
  ├─ match ownership by exact path#Resources.LogicalId definition source
  ├─ reject duplicate/missing ownership and unowned inline actions
  ├─ preserve trust, boundary, managed policy, inline policy, actions + source
  └─ emit ownership-separated build/iam/compiled-manifest.json
                         │
                         ▼
Access Analyzer + simulator + ownership-safe convergence
```

At package build time, the authoritative AIGP requirements YAML is included
byte-for-byte in the Delivery wheel and sdist. Independent consumers call
`load_packaged_iam_manifest(...)`; repository tooling that intentionally owns
both input locations may continue to call `load_iam_manifest(...)`.

```text
harness-permissions.yaml ──> Delivery package resource
                                      │
consumer extension YAML ──────────────┤
                                      v
                              typed IamManifest
```

Committed YAML carries desired ownership, never deployed account values.
The reusable requirement file never names a consumer. The application
extension selects concrete roles and source files; the compiler reads those
sources without taking ownership of their infrastructure lifecycle.

The certification manifest is also committed intent, not deployed state. It
registers local security proofs and typed integration edges while live account
simulation remains in the consumer adapter.

`agentic-iam` is split by owner so pure security decisions remain testable
without credentials and AWS effects remain behind one injected provider.

## Request flow

```text
application role catalog + Config profile
                    |
                    v
             contracts/RoleSpec
                    |
                    v
      validation/ + Policies validation hooks
                    |
          errors stop before effects
                    |
                    v
       planning/ desired <-> RoleSnapshot
                    |
                    v
          lifecycle/IamLifecycleService
             |
             +--> Access Analyzer: identity + trust policy validation
             +--> IAM simulator: desired custom policy + required context
             |
             v
       providers/IamProvider -- converge owned IAM artifacts
             |
             +--> IAM simulator: resulting principal + boundary/Org detail
             +--> STS: attributed SourceIdentity/session-tag issuance
             |
             v
       AWS IAM role / boundary / policies / tags / instance profile
```

## Ownership

### Contracts

`RoleSpec` describes desired state with service, AWS, or federated trust
principals, explicit STS assumption actions, source-account/source-ARN
conditions, source-identity and session-tag requirements, permissions boundary,
and explicitly owned policy/tag namespaces. Policy JSON is recursively frozen
when the contract is created. `RoleSnapshot` captures observed state.
`IamPlan` explains changes and validation findings. Simulation contracts
normalize action/resource decisions, missing context, permissions-boundary
results, and Organizations results without retaining a policy body.

### Documents

Pure builders create account- and source-ARN-bound service trust policies,
correct `AssumeRole`, web-identity, or SAML actions, mandatory SourceIdentity
and tag constraints, and the stable inline policy document.

### Validation

Validation runs before mutation and detects:

- wildcard `iam:PassRole`;
- missing `iam:PassedToService`;
- wildcard-scoped IAM policy-mutation escalation actions;
- wildcard actions;
- missing action/resource/effect;
- `ForAllValues` conditions without a same-key `Null: false` guard.

Optional Policies capability hooks add findings without coupling the package to a
specific policy engine.

### Planning

The planner compares canonical trust and inline-policy documents, permissions
boundary, owned managed policies, and owned metadata. It never claims ownership
of an unrelated inline policy, attachment, or tag.

### Providers

`IamProvider` is the control-plane port. `AwsIamProvider`:

- accepts injected IAM, STS, and Access Analyzer clients;
- uses paginators for role policies, attachments, tags, simulation, and
  paginated Access Analyzer findings;
- sets the permissions boundary in `CreateRole`, preventing a creation-time
  privilege window;
- refreshes trust, description, duration, desired tags, boundary, inline
  policy, and managed attachments;
- removes only stale artifacts in the role's declared owned namespaces;
- preserves an observed permissions boundary unless its exact ARN is declared
  owned and explicit replacement/removal is requested;
- validates identity and trust policy documents before mutation;
- issues real STS `AssumeRole` requests with opaque SourceIdentity, tags, and
  transitive keys;
- refuses to silently accept an immutable role-path mismatch;
- verifies that an existing instance profile contains the requested role;
- detaches every inline and managed policy before role deletion;
- converts provider failures into `IamProviderError` with operation, resource,
  and remediation.

### Lifecycle

`IamLifecycleService` composes profile, provider, reporter, validation hooks,
and evidence hook. The order is:

```text
validate -> inspect -> plan -> require expected matrix
         -> Access Analyzer -> discover context -> simulate desired policy
         -> converge owned state -> simulate resulting principal -> evidence
```

The production profile requires an explicit `RoleSimulationPlan`, Access
Analyzer validation, and both pre/post simulation. The reusable plan generator
creates independent per-statement scenarios and deliberately does not invent
the inverse of conditional deny expressions; applications add those negative
scenarios explicitly. The local profile forbids mutation.

The evidence hook is best-effort and receives no policy body, credential,
principal attribute, or session tag value.

If mutation succeeds but post-apply simulation fails, lifecycle restores the
complete pre-image: trust, description, session duration, permissions boundary,
inline policies, managed attachments, and tags. A newly created role is
deleted. Rollback failure is a separate sanitized terminal error.

### Integrations

| Capability | Integration |
| --- | --- |
| Config | `profile_from_mapping` converts a bounded mapping into an immutable IAM profile. |
| Identity | `IdentitySessionEvidence` validates opaque source identity/session tags, builds simulator context, and creates concrete attributed STS requests. |
| Policies | `IamValidationHook` contributes policy-engine-specific findings, and `agentcore_policy_management_role` owns delivery-only Policy/Gateway control-plane permissions. |
| Deployment | `DeploymentConsoleReporter` narrates lifecycle operations; Consumer deployment owns concrete resources. |
| Observability | Separate emit/query/audit/unmask requirements plus a delivery-only monitoring materializer for `aws/spans` discovery/filtering, alarms, and dashboards. |
| AgentCore Harness | Exact service trust and execution permissions, paired Harness/Runtime caller actions, endpoint resources, Identity/OAuth resources, image pull, and Runtime VPC condition guardrails. |

### Manifest ownership

`manifest/` owns generic models, safe YAML loading, action-ownership audit,
CloudFormation IAM-role discovery, and deterministic JSON rendering. It does
not choose repository paths or understand application role names.

For CloudFormation roles, ownership is exact:

```text
consumer extension
  definition_source: infra/.../template.yaml#Resources.ReleaseBuildRole
                         |
                         v exact equality
discovered AWS::IAM::Role definition source
                         |
             selected AIGP requirements
               + explicit application actions
                         |
                         v
          every discovered inline action owned or compilation fails
```

A role-name pattern may describe deployed naming, but it is not proof of source
ownership. Duplicate extension entries for one definition source, an expected
role not discovered, or an action outside the combined allowlist is a
fail-closed compiler finding.

The consumer owns:

- the extension YAML and repository-relative source globs;
- concrete `RoleSpec` values and application-only actions;
- CloudFormation templates and stack lifecycle; and
- when generated evidence is retained or published.

This separation keeps IAM inspection comprehensive without turning the IAM
capability into a Consumer deployment package.

Reusable delivery requirements remain role-neutral. AIGP manifest
describes CI image build, AWS supply-chain, report publication, managed
evaluation, telemetry query, and CD release-verification action sets. The
consumer extension selects which concrete CodeBuild or deployment role receives
each set and adds only application-specific actions.

### Amazon Bedrock AgentCore Harness boundary

AgentCore Harness is GA and shares AgentCore Runtime's trust boundary. IAM
models account- and exact-source-bound service trust; model, Gateway, logging,
Identity, Token Vault, provider-secret, and ECR resources; paired
Harness/Runtime/Memory actions; and immutable-version/named-endpoint access.
Managed VPC image pulls and customer private-image pulls are separate
permission profiles. Customer Memory data access is limited to event lifecycle
and retrieval, while deployment-time `GetMemory` and optional owned Memory
mutation use exact Memory ARNs.

Subnet and security-group conditions apply to the underlying
`CreateAgentRuntime`/`UpdateAgentRuntime` actions, not direct Harness actions.
CloudTrail records Harness management and data activity under resource type
`AWS::BedrockAgentCore::Runtime`; CloudTrail write permission does not belong in
the execution role.

## Consumer boundary

```text
src/example_application/deploy/deploy/iam.py
  owns: role names, model/resource ARNs, business topology, feature bindings
  uses: RoleSpec + IamLifecycleService + AwsIamProvider
  does not own: generic validation, Access Analyzer, diff, ownership-safe
                convergence, simulation normalization, STS issuance, evidence,
                instance-profile correctness, error translation
```

## Compatibility

`compatibility/` implements the former procedural API over the lifecycle
service. `roles.py` and `observability.py` are import façades only; ownership
lives in the folders above.

The monitoring materializer is an intent contract consumed by a dedicated
delivery role. Consumer assumes that role before changing the span metric
filter, alarms, or dashboard. Runtime, Gateway, Lambda, and API-host roles do
not inherit those control-plane permissions.

The policy materializer is a separate intent contract. Consumer assumes it
before Policy Engine/policy convergence, Gateway association updates, native
TPM/RPM changes, or rollout probes. Create/list exceptions are tag-guarded;
post-create engine and Gateway actions use ownership tags. Policy and
policy-generation children use exact parent-scoped ARN families because those
resource types do not expose `aws:ResourceTag`. Customer-managed-key access
separates the two AWS authorization contexts: caller IAM uses the AgentCore
Forward Access Session `aws:CalledVia` context on exact CMKs, while the KMS key
policy validates the real grant's `kms:ViaService`, operation set,
`EncryptionContextSubset`, and policy-engine encryption context.
