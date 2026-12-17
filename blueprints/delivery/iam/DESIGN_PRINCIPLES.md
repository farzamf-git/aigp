# Design Principles

## 1. Mechanism in AIGP, topology in the application

AIGP defines how roles are described, checked, planned, provisioned,
simulated, evidenced, and deleted. A consumer defines which roles and resources
exist.

## 2. Security decisions precede side effects

Validation, peer-policy hooks, Access Analyzer, context discovery, and expected
custom-policy simulation run before provider mutation. Wildcard PassRole,
unguarded `ForAllValues`, missing simulation context, and unexpected decisions
are errors.

## 3. Pure logic is credential-free

Contracts, document builders, validation, and diffing import no boto3 and make
no network call. A supplied `RoleSnapshot` is sufficient for complete local
planning.

## 4. AWS is an injected adapter

The lifecycle depends on `IamProvider`, not boto3. `AwsIamProvider` accepts
clients and owns pagination, service exceptions, normalization, and actionable
provider errors.

## 5. Least privilege is explainable

Every finding has a stable code, role, statement, message, severity, and
remediation. Every plan change has a reason. Simulator results retain the
decision factors needed to distinguish implicit deny, explicit deny,
permissions-boundary restriction, Organizations restriction, and missing
context.

## 6. PassRole is a first-class escalation boundary

PassRole is never wildcard-scoped. Service and associated-resource conditions
are modeled where possible, and critical pass paths are simulation candidates.

## 7. Convergence changes only owned IAM state

Role contracts declare their boundary and owned policy/tag namespaces.
Creation sets the boundary atomically. Reconciliation removes only stale
artifacts in those namespaces and preserves unrelated administration. An
observed boundary changes only with exact ownership proof and an explicit
replacement/removal request.

## 8. Runtime identity remains separate

IAM provisions AWS workload principals. Identity and Policies own runtime
caller authority. Their integration uses real attributed STS sessions, opaque
SourceIdentity, bounded/transitive tags, and exact AgentCore OBO resource
permissions, preserving modular reuse with or without an external IdP.

## 9. Evidence is content-free

Lifecycle evidence records operation, status, opaque role reference, change
count, finding codes, correlation reference, and provider error code. It never
contains a policy body, credential, principal attribute, or protected payload.

Monitoring control-plane permissions follow the same separation: the
delivery-only materializer may mutate the `aws/spans` metric filter, alarms, and
dashboard; runtime roles may emit telemetry but cannot change monitoring.

## 10. Destructive behavior is opt-in

Catalog deletion planning is disabled by default. Missing resources are
idempotent success during explicit teardown, while role-path and
instance-profile conflicts fail closed.

## 11. Profiles compose policy without forking code

Local, standard, and production profiles tune validation, warning enforcement,
simulation, trust requirements, and deletion policy. Applications select or
extend a profile through Config rather than branching provider logic.

## 12. Compatibility has a boundary

Legacy procedural functions are implemented over the lifecycle service and
kept in `compatibility/`. New capabilities belong in ownership packages and
must not grow the façade.

## 13. AWS capability contracts stop at their owner

IAM may encode current-GA trust, action, resource, and condition requirements
for AgentCore Harness, Identity, Runtime, and delivery roles. Versions,
endpoints, network topology, memory/filesystems, tools, sessions, and invocation
remain with Runtime/Orchestration and their provider profiles.
