# AIGP enterprise agent console

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Five personas use the Console, each with its own menu:

- **Admin** assigns users to personas and spokes in the existing AIGP Cognito
  pool.
- **Platform Controller** defines the hub controls (the enterprise) and creates
  each spoke (one line of business) end to end.
- **Builder** creates a use case, proves it against the controls and supplies
  the hook-up kit (Builder › Onboard a build).
- **Executor** approves, deploys, promotes and retires approved builds
  (Executor › Deploy lifecycle). The approver is never the preparer.
- **Observer** inspects fleet, traces, cost and evidence at use-case, LoB or
  organisation scope, does human review and raises findings.

Today the Console has four roles: `console-admin` (target: Platform
Controller), `console-builder`, `console-operator` (target: Executor) and
`console-observer`/`console-viewer` (target: Observer). Admin has no role
today. Target (plan CON-1, CON-2): see
[platform planes](docs/platform-planes.html) and
[the plan](docs/ROADMAP.md).

## Product Purpose

Build, control, and execute an enterprise's agents through an inspectable,
governed lifecycle. Visual configuration and editable generated configuration
describe the same system.

## Operating Context

The React/Cloudscape Console is hosted on CloudFront and uses an AIGP-owned
Cognito pool with a public PKCE client, finite roles and approved resource
scopes. The published AIGP SDK is consumed as immutable signed packages.
The SDK remains provider neutral; provider deployment, evidence, identity and
runtime inventory belong to approved adopter ports. Human Console identity,
application workload credentials and delegated end-user authority remain
separate boundaries.

## Capabilities and Constraints

- Admin, Platform Controller, Builder, Executor and Observer are the five
  target personas; spokes add to hub controls but never weaken them.
- Universal Control bindings constrain Build configuration and nomination.
- Build can nominate a certified candidate; execution owns preparation,
  approval, promotion, and execution.
- Each persona gets its own menu (target: no shared Welcome guide and no
  separate Application onboarding section). Dashboards group architecture and
  instances, with progressive health, cost, model and deployment details.
- Execution exposes nominated setup, gates, promotion, retirement, verification,
  tracking and immutable lineage.
- Releases separates platform SDK packages from deployed agent systems.
- Observability investigates scoped events, traces, logs and evidence. Human
  review exposes waiting decisions, escalation and explicit authorized resolution.
- Right-side cabinets explain architecture, guides and lineage. The
  per-persona Assistant supplies scoped suggestions that require human review
  and normal Apply. The AIGP agents (Policy Drafting, Contradiction Check,
  Evidence Review, Deployment Planning, Observability Triage, Build Review and
  IAM Review) only review, suggest and draft; they never act.
- Every model, tool and agent-to-agent call goes through the shared Gateway, in
  demo and in production.
- Applied Build setup binds use case, owner, supported runtime, SDK,
  orchestration, identity, budget and selected CI/evaluation requirements.
- Original delivery choices travel with certification and deployment; later
  edits cannot rewrite a running version's lineage.
- Overview columns show at most two recent entries.
- Cleanup preserves candidates used elsewhere and their evidence.
- Live runtime status must come from actual observations; a verified deployment
  alone does not establish that an agent is currently running.
- The user explicitly selected a separate approval and execution role
  (Operator today, Executor in the target).

## Brand Commitments

Keep the AIGP name and the existing enterprise Console's Cloudscape interaction
vocabulary. The user explicitly requests AWS Console / COA visual language:
compact navigation, progressive details, diagrams and functional color.

## Evidence on Hand

The signed AIGP SDK releases up to 0.4.3 are published and independently
verified; the evidence below was first recorded at 0.4.0.
The Console deployment and web publication have native read-back evidence,
including its preserved owned identity and successful owner PKCE sign-in.
Five genuine scoped role sessions passed 158 hosted permission exchanges and
25 signed-artifact checks. All 22 owner screens passed settled desktop/narrow
navigation, accessibility, layout and palette checks.
Reference SSM/SQS journeys prove their bounded reference data path.
Installed application adapters, configured shared services and source admission
do not by themselves prove ordinary application traffic, healthy runtime
operation or complete end-to-end trace coverage. Atomic recovery of an expired,
undispatched onboarding attempt passed native governed reconciliation. A
subsequent freshly approved attempt dispatched but remains uncertain after a
provider failure and lost client response. Its independent failure/accounting
resolution and ordinary successful consumer activation remain acceptance work.
The separate terminal-failure proof path, trusted invocation-deadline port and
future request-linkage changes have controlled checks; they do not resolve an
original request whose authoritative identity or accounting proof is missing.
Application acceptance currently shares the Gateway infrastructure fence;
separating those ownership boundaries requires reviewed migration that preserves
the existing unresolved operation, epoch and evidence.

## Product Principles

- Enforce governance at the server boundary.
- Separate composition from execution authority.
- Keep generated configuration inspectable and editable.
- Preserve evidence and lineage through cleanup.
- Display observed facts and make unknown state explicit.
