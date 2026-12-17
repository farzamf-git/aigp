# AIGP

AIGP is the reusable platform layer for building governed,
observable, production-grade agent applications. It separates generic
capabilities from application policy:

- AIGP packages own reusable mechanics, contracts, integrations, and safe
  defaults.
- Consumer applications own domain models, business rules, credentials,
  environment values, and composition.
- Dependencies point from the application into AIGP. AIGP packages
  never import consumer code.
- Core capabilities are always adopted; other capabilities are available
  a-la-carte, in coherent groups, or as the complete platform.

The full-adoption example installs `aigp-agentic-harness[full]`, declares
`FULL_PROFILE` in
`example-agent:src/example_application/app/blueprints.py`, validates that profile
at startup, and
connects every capability through consumer-owned adapters. Its shared execution
scope binds an opaque journey, trusted identity for authorization, privacy-safe
purpose-separated references for telemetry, and independent operational and
durable-audit sinks.

AIGP documentation names consumer-owned examples with a
`example-agent:` repository prefix rather than cross-repository relative
links. This keeps AIGP repository independently publishable and makes
the dependency direction explicit.

The workspace now builds three coordinated release artifacts: Runtime,
Delivery, and Testing. Canonical imports are `agentic_harness.*`,
`agentic_harness_delivery.*`, and `agentic_harness_testing.*`; legacy flat
imports are not supported. Published SDK releases have signed receipts and
consumer attestations in `blueprints/release/`. Publication and promotion use
the reviewed private CodeArtifact channel and the paired release controls;
inspect their actual state in the [release guide](../release/README.md). A
private package channel does not establish anonymous public installation.

## Read next

- [Roadmap](ROADMAP.md) — verified incomplete product work and provider-readiness
  acceptance; shipped behavior remains in its capability blueprint.
- [Architecture](ARCHITECTURE.md) — boundaries, domains, dependency direction,
  Draw.io source, and rendered image.
- [Platform planes](../../docs/platform-planes.html) — the plane and persona view of the
  architecture ([text version](../../docs/platform-planes.md)), with the
  [implementation plan](../../docs/ROADMAP.md).
- [Overall flow](FLOW.md) — request, asynchronous execution, evidence, and
  delivery flows.
- [Adoption patterns](ADOPTION.md) — core, group, a-la-carte, and full consumer
  examples.
- [Platform onboarding and adopter adapters](ONBOARDING_ADAPTERS.md) — enterprise
  allocation, inherited controls, effect ports, operational attachment, exact-run
  Temporal bindings and independently verified identity. Target: a use case
  joins through Build › Onboard a build and Execute › Deploy lifecycle, and
  durable runs use a Step Functions backend with Temporal on the roadmap
  ([implementation plan](../../docs/ROADMAP.md), BLD-3,
  EXE-1, EXE-9).
- [Capability graph and build order](../README.md) — package-level dependency
  rules.
- [Certification tooling](../testing/README.md) — reusable local-first plans,
  evidence, budgets, retry controls, lifecycle guards, and consumer adapters.
- Target design: the four planes, five personas (Owner (platform),
  Control, Build, Execute, Super user), hub and spokes, Gateway-only model, tool and
  A2A calls, RAG as a Gateway tool, and demo vs prod settings are on the
  [platform planes page](../../docs/platform-planes.html).

## Capability documentation standard

Every capability owns `README.md`, `ARCHITECTURE.md`,
`DESIGN_PRINCIPLES.md`, `BOUNDARIES.md`, and `BEST_PRACTICES.md`. The README
starts with concise “What it does” bullets, while the architecture document
must show ownership, dependency direction, integration seams, and consumer
adoption.

Markdown/ASCII is the canonical minimum because it is reviewable in diffs and
works for every a-la-carte package. Draw.io plus a rendered SVG/PNG is required
only when spatial topology, trust zones, or a multi-service critical path adds
information that text cannot show clearly. Identity and HITL therefore retain
dedicated visual diagrams; simpler capabilities intentionally use textual
architecture rather than decorative, inconsistent images.

## Capability index

### Mandatory shared foundation

These capabilities are part of every AIGP adoption.

| Capability | Documentation | Responsibility |
| --- | --- | --- |
| Contracts | [agentic-contracts](../shared/contracts/README.md) | Shared schemas, API/MCP/tool/structured-output projections, compatibility, guardrail protocol, and context firewall. |
| Configuration | [agentic-config](../shared/config/README.md) | Strict config primitives, loading, environment overlays, paths, AWS binding, and secret/reference resolution. Feature settings live with their owning capability. |
| Context compilation | [agentic-context](../shared/context/README.md) | Authorized source selection, minimization, tactic pipelines, prompt/handoff views, and content-free evidence. |
| Identity | [agentic-identity](../shared/identity/README.md) | Caller/workload identity, authorization context, propagation, audit, and AWS adapters. |
| Observability | [agentic-observability](../shared/observability/README.md) | Trace correlation, safe telemetry, spans, metrics, and events. |
| Prompt management | [agentic-prompts](../shared/prompts/README.md) | Versioned prompt artifacts, composition, hashing, and storage. |

### Optional shared services

| Capability | Documentation | Responsibility |
| --- | --- | --- |
| AWS SDK foundation | [agentic-aws](../shared/aws/README.md) | Explicit regional AWS clients/resources, safe generic retries, and throttle-scoped adaptive clients. |

### Governance

| Capability | Documentation | Responsibility |
| --- | --- | --- |
| Policies | [agentic-policies](../governance/policies/README.md) | Cedar decisions and AgentCore Gateway quota/policy convergence. |
| Guardrails | [agentic-guardrails](../governance/guardrails/README.md) | Code, Bedrock, and LLM safety planes. |
| Human review | [agentic-hitl](../governance/hitl/README.md) | Modular review contracts/lifecycle, atomic decisions, queues, SSE projection, and repository/workflow ports. |
| Evaluation | [agentic-evaluation](../governance/evaluation/README.md) | Datasets, evaluators, evidence, regression budgets, and AWS adapters. |
| Health | [agentic-health](../governance/health/README.md) | Liveness, readiness, reachability, quality, fleet state, and routing/deployment gates. |
| FinOps | [agentic-finops](../governance/finops/README.md) | Pricing, reservations, usage facts, budgets, and allocation. |

### Execution

| Capability | Documentation | Responsibility |
| --- | --- | --- |
| Caching | [agentic-cache](../execution/cache/README.md) | Exact, prompt, tool, embedding, and semantic cache mechanics. |
| Inference | [agentic-inference](../execution/inference/README.md) | Provider invocation and normalized model response handling. |
| Memory | [agentic-memory](../execution/memory/README.md) | Working and long-term memory contracts, stores, ledgers, and AgentCore strategies. |
| Durable execution | [agentic-durable](../execution/durable/README.md) | Checkpoint/replay and secured optional Temporal execution. |
| Orchestration | [agentic-orchestration](../execution/orchestration/README.md) | Phase graph, deterministic/planned execution, resume, and terminal gates. |
| AgentCore Runtime Integration | [agentic-agentcore-runtime](../execution/agentcore_runtime/README.md) | AgentCore request adaptation, hosting/controls, direct invocation, and deployment specs over shared Contracts and Observability. |

### Control-plane SDK domain

These are the SDK's `control_plane` packages. They are not the AIGP Control
plane of the [platform planes page](../../docs/platform-planes.html): in the
target design the Registry feeds the Control plane's approved catalog, and the
shared Gateway is Execution (E1).

| Capability | Documentation | Responsibility |
| --- | --- | --- |
| Registry | [agentic-registry](../control_plane/registry/README.md) | Target/capability catalog and AgentCore Registry adapters; never route selection. |
| Gateway | [agentic-gateway](../control_plane/gateway/README.md) | Authenticated, policy-enforced MCP/API/A2A/model network boundary. |
| Routing | [agentic-routing](../control_plane/routing/README.md) | Modular governed target selection and resilience, with optional Gateway/Registry adapters and physical-target evidence. |

### Delivery

| Capability | Documentation | Responsibility |
| --- | --- | --- |
| Deployment | [agentic-deployment](../delivery/deployment/README.md) | AWS resource convergence and guarded teardown mechanics. |
| IAM | [agentic-iam](../delivery/iam/README.md) | Role/trust contracts, least-privilege validation, diff, simulation, and lifecycle. |
| CI | [agentic-ci](../delivery/ci/README.md) | Enforceable profiles, supply-chain standards, immutable evaluation evidence, and release candidates. |
| CD | [agentic-cd](../delivery/cd/README.md) | Authorized promotion of an exactly verified deployable digest set, concrete gate evidence, deployed-state reconciliation, observation, rollback, and transition history. |

## Certification tooling

[Testing SDK](../testing/README.md) is a separately installable
development tool. It certifies selected capabilities through public contracts
but is deliberately absent from the runtime catalog and adoption profiles.

## Composition package

[`agentic_harness`](../shared/core/README.md) is intentionally thin. It provides:

- one canonical catalog of all 27 capabilities;
- dependency-closing, immutable adoption profiles;
- progressive adoption evidence and startup validation;
- typed, lazy cross-capability integration declarations;
- a framework-neutral execution scope; and
- a non-secret manifest suitable for diagnostics.

It does not proxy or re-export capability APIs. Consumers import each API from
the package that owns it, which keeps boundaries and a-la-carte use explicit.

Configuration follows the same ownership rule. For example,
`agentic_harness.control_plane.gateway.config` owns Gateway settings,
`agentic_harness.control_plane.routing.config` owns routing settings, and
`agentic_harness.shared.observability.config` owns observability settings. The Config capability
provides `ConfigModel`, loading, AWS/environment resolution, and compatibility
imports; the consumer application composes owner-local models in
`src/example_application/configs/settings.py`.

## Identity and observability interoperability

`agentic-identity` and `agentic-observability` do not import each other.
`agentic-contracts` supplies their neutral evidence envelope, reference-factory,
and sink protocols. `agentic_harness` supplies an optional integration bridge;
the consumer chooses concrete stores/exporters and the adoption profile.

This preserves all supported shapes:

- Identity without Observability;
- Observability without Identity;
- the mandatory shared foundation with local/no-op adapters;
- one optional capability or a domain profile;
- an AWS/AgentCore deployment with explicit adapters; and
- a complete profile with every capability wired to one journey.

The journey is not a credential or business record key. It may span multiple
traces, and durable/HITL continuations contain only opaque correlation and span
links. Current identity and authority are reconstructed and revalidated before
resumed effects.
