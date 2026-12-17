# Shared domain

The shared domain is the mandatory foundation used by every AIGP consumer:
contracts, configuration, context compilation, identity, observability, prompts, and the thin
composition/profile package.

Shared packages may depend only on other shared packages. This directory must
not become a generic utility layer; every reusable primitive requires a stable
owner and public contract.

Target (plan SIM-1): `shared/aws` merges into `shared/config` (v27, SIM-1 PR 7)
with a deprecation entry for the old import path. See [platform planes](../../docs/platform-planes.html), [implementation plan](../../docs/ROADMAP.md).

Internal ownership is organized by behavior rather than historical file size:

- Contracts separates components, external interfaces, agent messages, context
  boundaries, evidence, and guardrail contracts.
- Config owns configuration mechanics; feature packages own their settings.
- Identity separates authentication, actors, delegation, authorization,
  credentials/audit, and provider integrations.
- Observability separates instrumentation, execution context, evidence, and
  OpenTelemetry/AWS integrations.
- Prompts separates artifacts, composition, resolution, governance, lifecycle,
  stores, evidence, and optional integrations.
- Core composes profiles, adoption, typed integration edges, and execution
  scope without becoming a service locator.

## Library placement rules

Use this decision order for reused code:

1. Keep behavior inside its owning capability when reuse is limited to that
   capability or its adapters.
2. Promote a primitive to `agentic_harness.shared.<owner>` only when multiple
   capability domains need the same stable contract and the primitive can
   remain independent of Governance, Execution, Control Plane, Delivery, and
   consumer application code.
3. Put provider integrations below their owning capability's `integrations`
   namespace; do not hide provider coupling in Shared.
4. Delete unreferenced helpers instead of preserving them in a generic bucket.

The repository must not introduce root or package-level `lib`, `libs`,
`common`, `helpers`, or `utils` buckets. Those names obscure ownership and
create dependency cycles that the capability catalog cannot express.
