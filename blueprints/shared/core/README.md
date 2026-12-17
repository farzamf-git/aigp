# AIGP composition core

`agentic_harness.core` is the lightweight composition core inside the
`aigp-agentic-harness` Runtime SDK. It describes capabilities and profiles,
records adoption evidence, validates application-owned integration adapters,
and binds shared execution context. It does not replace capability APIs,
construct services, or own runtime behavior.

## What it does

- Builds dependency-closed a-la-carte, domain, and full adoption profiles.
- Records installed → configured → wired → tested → live-certified adoption.
- Registers lazy, typed cross-capability adapters at the application composition
  root and fails closed when a required adapter is missing.
- Binds identity-derived safe evidence and journey context without coupling
  Identity and Observability packages.
- The base Runtime distribution supplies every provider-neutral capability;
  provider SDK extras activate AWS, AgentCore, Gateway HTTP, OIDC, Temporal,
  Valkey, and ADOT integrations.
- `aigp-agentic-harness[full]` installs every provider SDK required by the
  Consumer reference application.
- `build_profile(...)` creates a validated manifest for an application selecting
  individual capabilities. Hard package and coherent-adoption requirements are
  included automatically; optional integrations remain opt-in.

See [AIGP guide](../../docs/README.md) for architecture and adoption
patterns.

## Canonical packaging

AIGP is published as three coordinated artifacts: Runtime, Delivery,
and Testing. The composition core is part of Runtime:

```python
from agentic_harness.shared.contracts import InterfaceContract
from agentic_harness.shared.config import ConfigModel
```

There are no legacy import bridges. Artifact certification builds all three
distributions, installs their wheels in a clean environment outside the
checkout, verifies exact version pins and PEP 561 markers, and imports the
public namespaces. Publication remains fail-closed until the private artifact
repository is configured in `blueprints/release/package-topology.toml`.

## Internal ownership

| Module | Owns |
| --- | --- |
| `capabilities.py` | Capability vocabulary, domain taxonomy, canonical catalog. |
| `profiles.py` | Dependency closure and a-la-carte/domain/full profiles. |
| `adoption.py` | Consumer manifest and progressive adoption evidence. |
| `integrations.py` | Typed definitions, lazy adapters, Identity–Observability bridge. |
| `execution.py` | Framework-neutral per-journey execution scope. |
| `composition.py` | Small application composition root joining the pieces above. |
| `catalog.py`, `models.py` | Stable public facades for catalog and model imports. |
| `control_bundle.py`, `clock.py`, `refusals.py` | Frozen v1 contracts (see below). |

Frozen contracts: `control_bundle.py` holds the `ControlBundle` v1 schema (every
control area as a typed field with a safe default, and the `CallContext` whose
`session_ref` comes only from the Runtime session ID); `clock.py` holds the
`Clock` port that every window, lease, override and TTL rule reads;
`refusals.py` holds AIGP's own refusal codes, each with a reason and a link to
the [error table](../../../docs/error-table.md). AWS error codes pass through
unchanged and never appear in that catalogue. `HookupKit` v1 and
`PlatformFactsReceipt` v1 live in `agentic_harness_delivery.deployment.hookup_kit`
and `ConformanceReport` v1 in `agentic_harness_delivery.ci.release.conformance`.
These are schema only; changing a field is a new schema version.

The package is intentionally not a dependency-injection container. Concrete
AWS clients, policy engines, stores, routers, and consumer services remain
owned by their capability or by the consuming application.
