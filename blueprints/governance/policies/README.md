# AIGP Policies

Reusable authorization, native traffic governance, and stateful policy
enforcement for agentic systems.

> **Target (plan CTL-5, CTL-7):** Control authors hub and spoke Cedar policies and the Dogwood session policy; Execution enforces them on the Gateway. The policy engine runs `LOG_ONLY` in demo and `ENFORCE` in prod. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Authors exact-operation and target-group Cedar policies for AgentCore Gateway.
- Converges AgentCore policy engines and Cedar, Dogwood temporal, or reviewed
  generated-policy definitions with strict
  validation, bounded retries, immutable-CMK handling, and `ACTIVE` polling.
- Starts AgentCore policy generation and exposes candidate assets and findings
  without silently promoting generated authorization.
- Defines native target, agent-identity, and user-identity TPM/RPM/connection
  limits and converges only AIGP-owned IDs without replacing unrelated
  Gateway limits.
- Builds Dogwood session-count and trusted cumulative-value budgets that
  complement native TPM/RPM and the durable FinOps ledger.
- Mirrors Gateway actions for local validation with the official Cedar CLI.
- Uses native AgentCore policy sessions for session-aware Gateway tool
  authorization, including multi-hop Gateway/Runtime propagation.
- Evaluates sequence, one-time, and freshness constraints against durable
  history only for internal, local, or non-Gateway orchestration actions.
- Publishes privacy-safe policy evidence and typed integration metadata for
  Identity, Contracts, Registry, Gateway, Routing, Orchestration, Durable, and
  Observability capabilities.

AgentCore Gateway remains the distributed authorization and traffic-enforcement
boundary. This package renders native configuration and calls native control
plane APIs; it does **not** install a second request interceptor. Native
Dogwood policy is the primary temporal control for Gateway-mediated MCP tools.
The host evaluator is a deliberate fallback for application actions that never
cross Gateway, rather than a competing enforcement layer.

## Ownership structure

```text
agentic_harness.governance.policies/
├── contracts/              Cedar, Dogwood, generated-policy, session, rate values
├── authorization/cedar/    exact actions and safe Cedar rendering
├── traffic/                target/agent/user TPM-RPM composition
├── temporal/               internal/local/non-Gateway host fallback
├── validation/             official Cedar CLI schema and decision tests
├── backends/agentcore/     native policy-engine and rate-limit adapters
├── evidence/               privacy-safe decision evidence
├── integrations/           typed seams to compatible AIGP modules
├── profiles/               offline and production compositions
├── agentcore.py            compatibility exports
├── local.py                compatibility exports
└── models.py               compatibility exports
```

New consumers should import from ownership packages or the stable top-level
API. Existing top-level imports remain supported.

## Native Gateway authorization

```python
from agentic_harness.governance.policies import (
    CedarPrincipalType,
    ProductionPolicyProfile,
    gateway_cedar_policy,
)

policy = gateway_cedar_policy(
    name="SupportTools",
    gateway_arn="arn:aws:bedrock-agentcore:us-west-2:123456789012:gateway/example",
    actions=("tickets___POST:/tickets/search",),
    principal_type=CedarPrincipalType.IAM,
)

profile = ProductionPolicyProfile.log_only(
    policy_engine_arn=(
        "arn:aws:bedrock-agentcore:us-west-2:123456789012:"
        "policy-engine/example-0123456789"
    ),
    cedar_policies=(policy,),
)
assert profile.association.as_sdk()["mode"] == "LOG_ONLY"
```

The mandatory rollout order is:

1. Render exact actions and representative allow/default-deny tests.
2. Run the official Cedar CLI locally.
3. Let AgentCore validate with `FAIL_ON_ANY_FINDINGS`.
4. Deploy policy definitions and Gateway association in `LOG_ONLY`.
5. Run a correlated cloud probe.
6. Promote definitions to `ACTIVE` and the association to `ENFORCE`.
7. Repeat the probe; restore `LOG_ONLY` on failure.

`LOG_ONLY` is the package and production-profile default.

Application composition owns concrete session-budget values and actions. The
Policies capability only validates and renders a generic
`DogwoodSessionBudget`; Consumer binds it to the decision-update contract and
keeps authorization policy rollout independently configurable.

## Native TPM/RPM controls

```python
from agentic_harness.governance.policies import AgentCoreTrafficBackend, gateway_rate_limit_suite

limits = gateway_rate_limit_suite(
    target_names=("bedrock", "credit-bureau"),
    token_target_names=("bedrock",),
    target_rpm=600,
    target_tpm=500_000,
    agent_rpm=180,
    agent_tpm=200_000,
    user_rpm=120,
    user_tpm=100_000,
)

AgentCoreTrafficBackend(region="us-west-2").converge(
    gateway_id="example-gateway-0123456789",
    policies=limits,
)
```

Target, agent, and user ceilings are independent policies. Combining all
dimensions into one key would limit only their intersection. Rate limiting is
capacity governance, not authorization, and is fail-open at the service
boundary. TPM applies only to inference targets; MCP/API/tool targets receive
RPM limits only. A user bucket requires an explicit Identity contract proving
that STS `SourceIdentity` is required under IAM auth or that the selected
subject claim is validated under `CUSTOM_JWT`. The Consumer deployment derives
the dimension expressions from the Gateway's actual authorizer and fails
closed on an incompatible IAM/JWT dimension.
For JWT ingress, workload/client and user quotas use distinct validated claims:
`client_id` (or provider-specific `azp`) for the calling application and
`sub` (or provider-specific immutable subject such as `oid`) for the user.
The backend uses individual create/update APIs so it cannot erase limits owned
by another deployment. The compatibility batch API requires explicit
exclusive ownership because `BatchPutGatewayRateLimits` replaces the complete
set.

## Native temporal policy and sessions

AgentCore temporal policies are Dogwood statements stored under
`definition.policy`. Every related Gateway request carries the same
`x-amzn-bedrock-agentcore-policy-session-id`; omission is a validation failure
when a temporal policy is attached. Gateway/Runtime-only chains propagate the
service-managed workload token automatically when all resources are in the
same account and Region.

```python
from agentic_harness.governance.policies import (
    AgentCorePolicyBackend,
    DogwoodPolicySpec,
    policy_session_headers,
)

policy = DogwoodPolicySpec(
    name="VerifyBeforeAssess",
    statement=(
        "permit (principal, "
        'action == AgentCore::Action::"consumer___assess", '
        'resource == AgentCore::Gateway::"arn:aws:bedrock-agentcore:'
        'us-west-2:123456789012:gateway/consumer") when temporal { '
        "formerly within 5m "
        'AgentCore::Action::"consumer___verify"::response'
        "{ eventResource: resource } };"
    ),
)
headers = policy_session_headers("opaque-session-id")
AgentCorePolicyBackend(region="us-west-2").converge(
    policy_engine_id="engine-0123456789",
    policies=(policy,),
)
```

Updating or adding temporal policy invalidates active sessions. The Gateway
client raises a typed HTTP 409 error carrying a fresh replacement session ID;
the Consumer adapter first persists that ID with optimistic locking. It retries
an explicitly idempotent read at most once and never replays a side-effecting
operation; durable execution resumes the latter through its normal idempotency
workflow. An unrelated HTTP 409 remains a generic transport error. Native
constraints are limited to 25 temporal policies per engine, three temporal
operators per policy, and a 24-hour maximum window. Session-count limits are
cooperative, not hard caller quotas, because a caller can start another
session.

Session budgets do not replace native Gateway TPM/RPM or FinOps. Dogwood owns
same-session count/cumulative policy, Gateway native limits own traffic
capacity by target/agent/user, and FinOps owns durable monetary reservation and
settlement across sessions.

The Gateway execution role must have narrowly scoped
`bedrock-agentcore:GetWorkloadAccessToken`. The IAM capability owns that grant.
Native telemetry is available through CloudWatch `AWS/Bedrock-AgentCore`
`TemporalLatency` and AgentCore policy span attributes. Gateway throttling is
recorded as native AgentCore span attributes; the deployment installs the
documented CloudWatch Logs metric filter over `aws/spans` before declaring
per-scope throttle alarms. The derived metric is isolated by bounded
`GatewayArn`, `LimitKey`, and exhausted `Metric` dimensions; resolved caller
values are never dimensions. A separate native `AWS/Bedrock-AgentCore`
`Throttles` alarm catches aggregate Gateway throttling.

`AWS_IAM` maps to the IAM Cedar principal schema and `CUSTOM_JWT` maps to the
OAuth-user schema. `AUTHENTICATE_ONLY` may be used to partition authenticated
traffic limits, but it is never silently promoted to `AgentCore::IamEntity`.
It verifies SigV4 but exposes no typed caller identity to AgentCore Policy.
Typed native Cedar therefore requires `AWS_IAM` or `CUSTOM_JWT`; an
authentication-only Gateway must authorize through an interceptor/downstream
boundary. Unauthenticated Gateway mode is rejected.

## Generated policy authoring

`AgentCorePolicyBackend.generate()` starts native policy generation and returns
the generation result plus per-policy assets/findings. It never deploys an
asset automatically. A consumer reviews the generated Cedar and findings,
selects one asset using `GeneratedPolicyAssetSpec`, validates it, and rolls it
out in `LOG_ONLY` before enforcement.

Natural-language generation requires a deployed Gateway because AgentCore uses
its target schema. Generation prompts may be processed in another Region
within the same geography, although stored data remains in the originating
Region; consumers must account for this in data-residency reviews.

## Host temporal fallback

Applications use this when the action is internal/local/outside AgentCore
Gateway, or when a verified provider capability gap prevents the equivalent
native aggregate from being materialized for that action schema. They own
action names, limits, windows, and the single-owner selection; AIGP owns
projection and enforcement semantics. A native and host copy of the same
constraint must never run concurrently.

```python
from datetime import UTC, datetime

from agentic_harness.governance.policies import (
    SequenceConstraint,
    TemporalEnforcementMode,
    TemporalHistoryProjector,
    TemporalPolicy,
    TemporalPolicyEnforcer,
)

policy = TemporalPolicy(
    name="case-flow",
    sequence=(SequenceConstraint(action="case:decide", requires=("case:verify",)),),
)
history = TemporalHistoryProjector(
    {"verification_completed": "case:verify"}
).project(durable_records)

result = TemporalPolicyEnforcer(
    mode=TemporalEnforcementMode.LOG_ONLY
).evaluate(
    policy=policy,
    action="case:decide",
    history=history,
    now=datetime.now(UTC),
)
```

## Consumer adoption

Consumer uses native policy sessions for supported Gateway tool-chain
constraints. It keeps internal phase actions, ordering, freshness limit, and
trace action map in
`src/example_application/agentic/policies/temporal.py` because those supervisor phase transitions do
not all cross Gateway. The supervisor delegates that fallback's history
projection and evaluation to AIGP and emits bounded evidence.

Gateway deployment similarly supplies concrete Consumer targets, principals,
contracts, quotas, and policy-engine identifiers to the public APIs. Its
Dogwood policy requires recent credit-bureau and open-banking responses before
the loan-origination decision tool can be invoked; that action is removed from
the broad Cedar permit so the temporal permit is authoritative.

The current AgentCore Lambda target schema accepts that prerequisite policy but
rejects the generated aggregate-count policy for the same action. Consumer
therefore keeps `session_budget_enabled: true` while selecting
`session_budget_backend: host`. The supervisor evaluates the same one-hour,
three-response budget from persisted trace entries immediately before the
side effect and records the response afterward. Deployment omits only the
unsupported native aggregate, so the two enforcement paths cannot overlap.

## Current AWS capability references

- [AgentCore Policy concepts](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html)
- [Session-based temporal policies](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-session-based-temporal.html)
- [Temporal policy authoring](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-temporal-authoring.html)
- [Guardrails as policy information providers](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-guardrails-in-policies.html)
- [Gateway rate-limit considerations](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-rate-limits-considerations.html)

## Dependency rule

The package depends on Contracts for immutable schemas and evidence envelopes.
All other AIGP integrations are typed ports or projections. It never imports
Consumer code, parses credentials/JWTs, discovers targets, or executes tools.

## Certification

The data-only manifest at `certification/manifest.json` registers deterministic
local, architecture, contract, and consumed-integration probes. Policies owns
proof that it consumes Contracts, trusted Identity dimensions, and an injected
Observability sink; downstream consumers own proof that they apply policy
outputs correctly.
