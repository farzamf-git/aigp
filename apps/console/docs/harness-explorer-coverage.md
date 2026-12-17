# Capability explorer source and coverage

The read-only explorer lives at `/releases?view=harnesses&harness=rag`.
It contains every capability declared in
`sdk/runtime/src/agentic_harness/core/capabilities.py`, followed by **Core
composition** and **Testing & certification**. Core and Testing are platform
entries, not additions to the canonical capability count.

The "Control plane" domain below is the SDK domain `control_plane` (Gateway,
Registry, Routing). It is not the target Control plane persona workspace, where
the Gateway sits in Execution and the catalog in Control. See [platform planes](../../../docs/platform-planes.html) and [the plan](../../../docs/ROADMAP.md).

| Domain | Canonical entries |
| --- | --- |
| Shared | Contracts, Configuration, AWS foundation, Identity, Observability, Context, Prompts |
| Governance | Policies, Guardrails, Human review, Evaluation, Health, FinOps |
| Execution | AgentCore Runtime, Inference, Orchestration, Durable execution, Memory, Cache, RAG |
| Control plane (SDK domain `control_plane`) | Gateway, Registry, Routing |
| Delivery | Deployment, IAM delivery, Continuous integration, Continuous delivery |
| Platform entries | Core composition, Testing & certification |

Every entry contains ownership and exclusions, neutral inputs/outputs, a
three-step owner flow, specific capability facets, adopter seams, public imports,
source/blueprint paths and a real SDK composition example. Package requirements,
profile requirements and integration partners remain distinct.

The **Ownership**, **Adoption** and **Evidence** tabs reveal detail progressively.
Certification probes and provider-live obligations are declarations read from
each owner manifest. They are never presented as executed results. Installed,
configured, wired, tested and live-certified describe cumulative evidence
requirements; no application adoption state or runtime health is fabricated.
The SDK, Console application and enterprise adopter have separate ownership
descriptions for every entry.

## Reproduction

The generator uses Python's AST and standard library. It reads the canonical
source and owner certification manifests without importing the SDK, creating
clients or making provider calls.

```sh
python3 apps/console/web/scripts/generate-platform-catalog.py
python3 apps/console/web/scripts/generate-platform-catalog.py --check
```

To independently verify the declared catalog and the displayed public imports
against installed signed SDK 0.2.1 wheels, supply an isolated interpreter:

```sh
python3 apps/console/web/scripts/generate-platform-catalog.py --check \
  --published-python /absolute/path/to/published-sdk-venv/bin/python
```

That verifier checks all three distribution versions, requires module paths in
`site-packages`, compares all canonical capability/dependency records and
resolves every displayed public API symbol. It does not claim that those
capabilities are configured or live-certified in the hosted application.

`platformCatalog.content.json` holds curated source-grounded descriptions.
`platformCatalog.generated.json` holds authoritative metadata, source digest,
declared probes and provider-live requirements. The frontend resolves both in
`platformCatalog.ts`. Its Vitest coverage runs the generation check and proves
that removing RAG from the curated coverage fails the guard.

## Interaction and access

- `HarnessExplorer()` and `HarnessLink({ harness, children })` make no API read
  or mutation. They remain within the parent Releases authorization boundary.
- Search uses the accessible label **Find a capability**. Domain selection uses
  **Capability domain**. Buttons use **Inspect {title}**, with pressed state.
- Links and selection retain unrelated query parameters. Browser history
  restores selection; an unknown capability has an explicit warning.
- Source/code remains read-only. There are no simulated configure, run,
  certification, resource creation or runtime-health controls.
- The split inspector collapses according to its container width, including
  an open knowledge cabinet. The map has a bounded scroll region; a keyboard
  jump link reaches the selected inspector, and narrow deep links focus it.
  At narrow widths the flow and evidence stages become a single reading
  column; code wraps and retains keyboard focus.

These are frontend changes. Provider lifecycle, API/SDK semantics, shared
identity and deployment authority remain outside the explorer's ownership.
