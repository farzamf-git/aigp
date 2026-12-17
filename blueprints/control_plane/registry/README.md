# AIGP Registry

Reusable registration, curation, discovery, and inventory for agentic
platforms. AIGP uses the GA AWS Agent Registry for managed records and a
provider-neutral in-memory catalog for local or unsupported resource kinds.

Target (plan CTL-4): Control owns the catalog by ARN, and release approval uses
the native AWS Agent Registry approval for the record lifecycle. See [platform planes](../../../docs/platform-planes.html), [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Defines typed registration manifests for agents, MCP servers, skills,
  gateways, APIs, model targets, and custom resources.
- Enforces protocol or enterprise admission profiles before any provider write.
- Creates and revises GA Registry records, submits them for approval, and
  supports approve, reject, deprecate, synchronize, browse, search, and batch
  retrieval operations.
- Resolves runtime targets using a deterministic Registry → local catalog →
  configuration fallback with bounded, invalidatable caching.
- Uses Identity's canonical target-requirement model and validates logical
  model prompt references through Prompt Management before publication.
- Carries contract, telemetry, audit, health, evaluation, and policy
  requirements without taking over authorization, routing, or invocation.
- Emits payload-free target evidence through host-injected observability hooks.
- Projects already-governed discovery results into system-trust Context
  fragments while excluding provider addresses and arbitrary attributes by
  default.

## Ownership-based package layout

```text
agentic_harness.control_plane.registry/
├── core/           immutable records and lifecycle vocabulary
├── registration/   manifests, profiles, admission, descriptor projection,
│                   publication application service
├── discovery/      provider-neutral resolution and fallback
├── governance/     approve, reject, and deprecate use cases
├── ports/          provider protocols
├── providers/
│   ├── aws/        GA control-plane and data-plane adapters
│   └── memory/     local catalog provider
├── integrations/   observability, prompts, and Context projections
├── config.py       reusable Registry configuration
└── catalog.py, agentcore.py, resolver.py, telemetry.py
                    stable compatibility import facades
```

Provider SDK wire shapes belong only in `providers/aws` and
`registration/descriptors.py`. Application topology and domain names do not.

## Adoption

Consumers may use only the pieces they need:

```python
from agentic_harness.control_plane.registry import (
    AgentManifest,
    AgentRegistryControlPlane,
    AgentSkill,
    RegistryAdmission,
    RegistryPublicationService,
)

manifest = AgentManifest(
    name="claims-reviewer",
    description="Reviews a claims package",
    endpoint="https://gateway.example/claims-reviewer/invocations",
    runtime_arn="arn:aws:bedrock-agentcore:region:account:runtime/claims-reviewer",
    skills=(
        AgentSkill(
            skill_id="claims-review",
            name="Claims review",
            description="Reviews evidence against policy",
        ),
    ),
)
publisher = RegistryPublicationService(
    AgentRegistryControlPlane("us-west-2"),
    RegistryAdmission(),
)
record_id = publisher.publish("registry-id", manifest)
```

For runtime discovery, configure `RuntimeResolver` with an
`AgentCoreRegistryAdapter`, optional local `Registry`, and static fallback map.
Both caches support a TTL and explicit `invalidate()`.

## Certification

The data-only manifest at `certification/manifest.json` registers stable
`control_plane.registry.*` adapters without coupling the runtime package to the
Testing capability.

**Local evidence** proves typed manifests, minimum admission profiles,
all-or-nothing validation, lifecycle transitions, deterministic fallback,
cache invalidation, and the Registry/Contracts/Identity/Prompts public seams
with in-memory or injected SDK clients.

**Provider-live evidence** uses one disposable GA Agent Registry record to prove
create or revise, submit/approve when applicable, discover, deprecate/delete,
and payload-free evidence. It describes target metadata only; it does not prove
authorization, routing suitability, Gateway reachability, or invocation.

## Consumer adoption

The consumer application:

- owns only consumer capabilities and topology composition in
  `src/example_application/deploy/deploy/registry.py`;
- derives MCP tool definitions from the Contracts capability;
- publishes typed manifests through the reusable production admission and
  publication service;
- requires identity, contracts, telemetry, immutable audit, health, evaluation,
  and policy references on every production record;
- owns Registry settings under `settings.registry`, with historical runtime
  fields retained only as compatibility aliases;
- wires discovery evidence to the Observability capability.

## Dependency rule

The capability depends on `agentic_harness.shared.config`,
`agentic_harness.shared.contracts`,
`agentic-identity`, and `agentic-prompts`. It must not
import consumer application, deployment, tool, script, Identity, or
Observability implementations. AWS clients are created lazily inside providers.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).
