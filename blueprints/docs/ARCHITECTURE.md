# AIGP architecture

For the implemented SDK/Console entry points and an end-to-end review diagram,
see the [architecture source map](../../docs/architecture-source-map.md).
This page's editable Draw.io/PNG pair shows capability ownership and implemented
flows; it is not a deployment inventory or provider-readiness receipt.

![AIGP architecture](architecture.png)

The editable source is [`architecture.drawio`](architecture.drawio).

## Architectural shape

The product has two composition levels. An application adopts the SDK's Core,
Shared and selected capability domains. The Console composes those APIs into
Control (versioned profiles), Build (source/configuration/tests and immutable
candidates), Execute (reviewed changes and independent acceptance), and scoped
operations. The Console API and provider ports are application code; they are
not imported by the reusable SDK.

The `agentic_harness` composition package sits above, not inside, the
capability implementations. It declares what an application adopts and checks
that the declaration matches the installed environment. It does not become a
service locator or proxy.

The capabilities form five repository and adoption domains:

- **Shared:** mandatory contracts, config, context compilation, identity,
  observability, and prompts;
  optional AWS SDK foundation; plus the thin composition package.
- **Governance:** policies, guardrails, HITL, evaluation, health, FinOps.
- **Execution:** runtime, inference, orchestration, durable execution, memory,
  and caching.
- **Control-plane SDK domain:** Registry, Gateway, and routing. This is the
  SDK's `control_plane` package (`agentic_harness.control_plane`), distinct
  from the AIGP Control plane below.
- **Delivery:** deployment, IAM, CI, and CD.

The diagram shows conceptual integration, not permission for circular Python
imports. Packages use narrow protocols and immutable contracts for optional
cross-capability seams. The consuming application wires concrete services.

The horizontal critical path is Gateway → authorization → request-stage cache
→ Routing → Execution. Registry is deliberately outside that sequence: it
supplies validated target definitions and candidates into Routing but never
selects a target. The request-stage cache box is the lookup/decision point of
the Execution Cache capability; cache fill, invalidation, and reconciliation
remain in that capability rather than a second cache owner.

## SDK domains and AIGP planes: two meanings of "plane"

The five domains above are SDK packaging and ownership domains. The AIGP
platform design uses "plane" in a different sense: four planes (Control,
Build, Execution, Observability) used by five personas (Owner (platform),
Control, Build, Execute, Super user) across one hub and many spokes. In
that design, the Control plane defines the signed hub and spoke bundles, the
approved catalog (with the Registry), the budgets and the CI/CD baseline; the
shared AgentCore Gateway is Execution (E1), and every model, tool and A2A call
goes through it in demo and prod. Retrieval (RAG) is one Gateway tool; MCP
servers are shared (hub) or spoke-level Gateway targets. On `main` the Console
side navigation groups sections by owning persona, the Execute persona holds
the observability views, and "application onboarding" is split into Build ›
Onboard a build and Execute › Deploy lifecycle. See the
[platform planes page](../../docs/platform-planes.html) and the
[implementation plan](../../docs/ROADMAP.md) (work packages
CON-2, BLD-3 and EXE-1).

## Ownership invariants

1. Gateway is the authenticated network and policy-enforcement boundary.
2. Registry describes targets and capabilities but never selects them.
3. Routing selects targets and owns resilience, but invokes through Gateway.
4. Inference invokes exactly the selected endpoint/API/model; it never performs
   hidden cross-endpoint fallback.
5. Contracts validate inputs and outputs around every boundary.
6. Context Compilation authorizes, minimizes, budgets, and renders a fresh
   destination-specific view before prompt assembly or agent handoff. It never
   becomes a source of record.
7. Identity and policies authorize before context inclusion, cache, routing,
   memory, or invocation.
8. Caching may avoid work but never bypass authorization or contract checks.
9. FinOps reserves budget before uncached provider work and reconciles actuals.
10. Health informs routing and deployment without replacing observability.
11. Observability exposes decision and execution evidence with declared
    coverage; immutable audit remains distinct from sampled telemetry. Missing
    spans or provider observations do not become synthetic success.
12. Runtime executes, orchestration sequences, and durable execution persists
    progress; none should absorb the others' responsibilities. Runtime may
    adapt an already-selected AgentCore, Lambda, HTTPS-container, or local host,
    but may not discover or reroute it.
13. CI requires evaluation evidence and emits signed, content-addressed
    deployable artifacts; CD verifies that exact release, delegates resource
    changes to deployment/IAM, and accepts a candidate only after deployed state
    proves every approved digest was applied.
14. IAM reusable requirements stay application-neutral. Consumers own concrete
    role bindings and infrastructure sources; generated inventory evidence does
    not transfer lifecycle ownership away from Python catalogs or
    CloudFormation stacks.

## Dependency enforcement

`tests/unit/test_repository_architecture.py` parses every canonical package
source file and rejects imports from application roots. The artifact-only
packaging gate builds with workspace sources disabled, installs the three
wheels into a clean environment, and verifies imports resolve outside the
repository checkout.

The consumer application is allowed to depend on all AIGP packages. The
reverse direction is forbidden.

## Identity-aware evidence architecture

```text
                       trusted application composition root
                                      │
             ┌────────────────────────┴────────────────────────┐
             │                                                 │
     verified IdentityContext                         opaque JourneyContext
 principal · agent · workload · authority          trace/session/attempt links
             │                                                 │
             └────────────── Identity–Observability ────────────┘
                                  bridge
                                    │
                 ┌──────────────────┴──────────────────┐
                 │                                     │
      purpose-separated safe references        full trusted identity
      telemetry · queries · diagnostics        authorization only
                 │                                     │
       CloudWatch / AgentCore spans             policy decision + durable
       logs · metrics · linked traces           unsampled identity audit
```

The bridge is an application/core composition concern, not a dependency from
Identity to Observability or vice versa. Leaf capabilities receive narrow
evidence hooks and can run with explicit no-op or in-memory adapters.

One journey may contain several traces. Async dispatch, durable checkpoints,
retries after the original context expires, and HITL waits end the current
trace. The continuation stores an opaque journey reference plus predecessor
span-link evidence; resumed work starts a linked trace, re-attests the current
workload, and revalidates authority.

## AWS evidence-plane boundary

```text
application/runtime telemetry ──OTel/ADOT──▶ CloudWatch + AgentCore views
authorization state change ──transaction/outbox──▶ immutable application audit
AWS IAM/STS and service API calls ───────────────▶ CloudTrail
optional Cognito/Entra authentication events ───▶ provider audit
```

CloudWatch is the sampled operational investigation plane. The application
identity audit is the unsampled record of authentication, binding, authority,
delegation, authorization, review, and response release. CloudTrail records AWS
API actors and resource activity; it does not explain Consumer authorization
and is joined only through bounded request/resource/session references.

## No-external-IdP profile

External identity providers are optional adapters. A consumer can use a trusted
local principal, API-key profile, or workload authentication and still produce
the same normalized identity and evidence contracts. Adding Cognito, Entra ID,
or another OIDC provider enriches authentication strength, issuer/tenant,
freshness, and provider-event references without changing downstream policy,
Gateway, runtime, audit, or observability APIs.

## Manifest onboarding and operating evidence

An allocated application submits signed source/schema artifacts and approved
consumer mappings. The compiler checks owner constraints and actual Settings
validation before emitting immutable output. Planning, approval, apply and
dispatch bind exact content and current authority; atomic intent and
preservation checks prevent silent stale execution.

Independent provider read-back establishes effect completion. Registry records
describe configured services; scoped observations establish resource, health,
trace and cost facts separately. Budget constraints can overlap the same spend,
so committed balances are not a fleet cost total. Unknown delivery or accounting
stays unknown until the corresponding trusted resolution contract closes it.

Shared-resource maintenance and terminal nonacceptance are explicit governed
journeys. They preserve historical records and monetary obligations rather than
replaying a paid effect or treating a failed acceptance as successful activation.
See [application onboarding](APPLICATION_ONBOARDING.md) (target: Onboard a
build plus Deploy lifecycle),
[coordination](acceptance-coordination.md), and
[consumer budget/observability](consumer-budget-observability.md).

Optional durable-execution adapters and Temporal operations interfaces are
implemented. Production Temporal provisioning remains deferred; provider
acceptance and full coverage are tracked independently in the [roadmap](ROADMAP.md).

Target (plan EXE-9): a Step Functions backend on the existing durable port
carries the Executor's retry, cancel and drain in demo and prod. Temporal Cloud
and self-run Temporal (`temporal-production.yaml`) stay roadmap options, with
`temporal-validation.yaml` as the test aid for both. See the
[platform planes page](../../docs/platform-planes.html) and the
[implementation plan](../../docs/ROADMAP.md).
