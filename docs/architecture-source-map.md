# Architecture source map

This map connects the [architecture](../blueprints/docs/ARCHITECTURE.md) to
canonical implementation owners. Paths identify source, not deployment evidence.

## SDK and application composition

| Boundary | Canonical source | What it owns |
| --- | --- | --- |
| Core composition | [`core/`](../sdk/runtime/src/agentic_harness/core/) | Capability catalog, profiles, progressive adoption and typed integration registration |
| Shared foundation | [`shared/`](../sdk/runtime/src/agentic_harness/shared/) | Contracts, configuration, destination-specific context, identity, observability and prompts |
| Governance | [`governance/`](../sdk/runtime/src/agentic_harness/governance/) | Policy, guardrails, review, evaluation, health and FinOps mechanics |
| Control Plane | [`control_plane/`](../sdk/runtime/src/agentic_harness/control_plane/) | Registry descriptions, Gateway transport/authorization and routing selection |
| Execution | [`execution/`](../sdk/runtime/src/agentic_harness/execution/) | Runtime hosts, inference, orchestration, durable execution, memory and cache |
| Delivery | [`agentic_harness_delivery/`](../sdk/delivery/src/agentic_harness_delivery/) | CI/CD, IAM/deployment adapters and authenticated onboarding client |
| Testing | [`agentic_harness_testing/`](../sdk/testing/src/agentic_harness_testing/) | Certification runner, evidence and explicit provider probes |

Two meanings of "plane" exist. The `control_plane` row above is an SDK
capability domain (Gateway, Registry and Routing). It is not the Control plane
of the [platform planes page](platform-planes.html), where Control defines the
hub and spoke controls, Build creates and proves use cases, and Execution runs
them (the shared Gateway is part of Execution).

Core is the application composition contract. Shared is a set of owned
capabilities, not a miscellaneous utility layer. Consumers choose profiles,
install provider dependencies, wire concrete adapters and validate each boundary.
Runtime hosting is narrower than the Runtime SDK distribution; AgentCore support
lives under [`execution/runtime/agentcore/`](../sdk/runtime/src/agentic_harness/execution/runtime/agentcore/).

## Architecture diagrams

Each diagram in [`architecture/`](architecture/) is a draw.io source with its PNG and SVG exports and one doc. The [platform planes page](platform-planes.html) links them in How it works, Governed request (the Architecture diagrams button).

- [Gateway interceptors](architecture/gateway-interceptors.md): the four interceptor functions, their inputs and refusal codes.
- [Governed call](architecture/governed-call.md): Console, Try the agent, Runtime, Gateway and targets, with the agentcore-wiring checks.
- [Control → Execution delivery](architecture/control-delivery.md): publish to the interceptors, with the single owner and control-delivery check of each hop.
- [Deploy readiness](architecture/deploy-readiness.md): CI, preflight and post-deploy tiers, check families, modes and doctor checks.
- [Token flow](architecture/token-flow.md): the tokens of one governed call, who mints and who checks each one.
- [Gateway binding lifecycle](architecture/binding-lifecycle.md): quarantined to verified.
- [Client versions: N and N-1](architecture/client-versions.md): how a client version advances.
- [Budget hold → settle → reconcile](architecture/budget-hold-settle.md): the budget states of one call.
- [Executor Pause → Gateway overrides](architecture/overrides-pause.md): how Pause, Disable route or Revoke credential reaches every call.
- [Hook-up stage lease](architecture/stage-lease.md): one hook-up per stage at a time.

## Console: Control, Build and Execute

| Boundary | Canonical source | Behavior |
| --- | --- | --- |
| HTTP and authorization | [`main.py`](../apps/console/api/src/aigp_console_api/main.py), [`auth.py`](../apps/console/api/src/aigp_console_api/auth.py) | Authenticated scoped API; current server-owned action/scope checks |
| Control/Build/Execute services | [`services.py`](../apps/console/api/src/aigp_console_api/services.py) | Versioned controls, system/candidate relationships and reviewed execution |
| Work and review | [`work.py`](../apps/console/api/src/aigp_console_api/work.py) | Durable commands and neutral worker/approval ports |
| Manifest onboarding | [`onboarding/`](../apps/console/api/src/aigp_console_api/onboarding/) | Allocation, trusted source inventory, configuration compilation, plans, grants and effect lifecycle |
| Persistence | [`onboarding_repository.py`](../apps/console/api/src/aigp_console_api/onboarding_repository.py) | Scoped records, command idempotency and atomic revision/absence checks |
| Native composition | [`providers/aws/`](../apps/console/api/src/aigp_console_api/providers/aws/) | Approved provider integrations, current native reads and independent evidence |
| Shared Gateway interceptors | [`shared_gateway.py`](../apps/console/api/src/aigp_console_api/providers/aws/shared_gateway.py), [`override_reader.py`](../apps/console/api/src/aigp_console_api/providers/aws/override_reader.py), [`shared-interceptors.yaml`](../apps/console/infra/templates/shared-interceptors.yaml) | Admission, budget holds, Guardrails, settlement, observation and reconciliation on each governed call; diagram: [Gateway interceptors](architecture/gateway-interceptors.md) |
| Operations projection | [`operations.py`](../apps/console/api/src/aigp_console_api/operations.py), [`budget_contracts.py`](../apps/console/api/src/aigp_console_api/budget_contracts.py) | Authorized catalogue/resource views and distinct financial observations |
| Console UI | [`web/src/`](../apps/console/web/src/) | Scoped workspaces, review/approval journeys, dashboards and resource inspectors |

Onboarding's service/compiler/executor use explicit registered ports. A source
manifest does not select executable code from a browser. Installed factory,
source, schema, owner policy and artifact selectors must be approved by the host.
Historical plans and receipts remain immutable; current authorization and
provider observations have their own revisions and expiry.

## End-to-end review path

```mermaid
flowchart LR
    App["Application exporter and CI"] --> Source["Signed source manifest and artifacts"]
    Source --> Onboard["Allocated scoped onboarding"]
    Controls["Control profiles and owner rules"] --> Onboard
    Onboard --> Compile["Validated immutable configuration"]
    Compile --> Plan["Exact effect plan and approval"]
    Plan --> Worker["Current grant and atomic intent"]
    Worker --> Provider["Approved provider adapter"]
    Provider --> Verify["Independent read-back"]
    Verify --> Views["Scoped operations and evidence"]
```

The diagram's arrows describe responsibility and data flow. They do not grant
IAM rights, authorize deployment or prove a provider result. In-flight ambiguity
retains accounting and fences. Maintenance and terminal nonacceptance have
separate owner-approved evidence and atomic preservation checks.

## Identity, costs and observability

Identity adapters normalize verified principals and workload authority.
Authorization precedes context inclusion and provider effects. Browser PKCE and
workload client credentials are separate identities. Secret values stay in
approved providers; the Console exposes permitted metadata and references.

FinOps enforces admission/reservation and reconciles actual outcomes. Budget
limits for different subjects and periods can overlap the same spend and must
not be added into a total. Committed balances, remaining amounts, uncertain
liabilities, usage estimates and final billing remain distinct observations.

Telemetry joins exact scoped resource references. Catalogue entries remain
configured intent until independently observed. Projected consumer health
summaries are not raw provider logs; absent spans or observations are unavailable,
not invented success. The
[budget/observability guide](../blueprints/docs/consumer-budget-observability.md)
details those read boundaries.

## Operational design considerations

| Concern | Implemented boundary and deployment responsibility |
| --- | --- |
| Operational excellence | Exact plans, command journals and independent read-back; operators retain release/rollback evidence |
| Security | Scoped grants, trusted artifacts and finite provider ports; deployments select issuer, key and least-privilege bindings |
| Reliability | Idempotency, CAS, retained ambiguity and explicit reconciliation; topology and recovery objectives belong to the deployment |
| Performance | Bounded reads/transactions and selected adapters; latency and capacity require workload-specific measurement |
| Cost | Admission and settlement contracts; local checks do not authorize paid provider traffic |
| Sustainability | Local adapters and bounded work avoid unnecessary remote execution; deployment utilization remains an operating decision |

Optional Temporal adapters, operations surfaces and production hosting source
are implemented. Production provisioning and native operating acceptance remain
owner-deferred. See the
[roadmap](../blueprints/docs/ROADMAP.md) for provider and coverage gates.
Target (plan EXE-9): a Step Functions durable backend, with Temporal Cloud and
self-run Temporal both on the roadmap; see the
[implementation plan](ROADMAP.md).

## Platform planes page

| Boundary | Canonical source | What it owns |
| --- | --- | --- |
| Planes page and generator | [`tools/platform_planes/`](../tools/platform_planes/) | Builds [platform-planes.html](platform-planes.html) from [platform-planes.md](platform-planes.md), its research sources and the [implementation plan](ROADMAP.md) |

## Validation sources

[`test_repository_architecture.py`](../tests/unit/test_repository_architecture.py)
enforces package ownership. Packaging tests under
[`tests/packaging/`](../tests/packaging/) check installed artifact boundaries.
Console API tests live under [`api/tests/`](../apps/console/api/tests/), with web
tests and controlled browser journeys under [`web/`](../apps/console/web/).
Use the [local gate](local-validation.md) and report its actual evidence.
