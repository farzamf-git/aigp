# AIGP

## Product applications

- [AIGP Console](console/README.md) — lightweight Control, Build, and Execute
  operator experience over the public Runtime, Delivery, and Testing SDKs.

AIGP is a composable SDK for governed, observable agentic
applications. Capability ownership remains explicit while release packaging is
consolidated across 27 capabilities into three coordinated distributions:

| Distribution | Import namespace | Contains |
| --- | --- | --- |
| `aigp-agentic-harness` | `agentic_harness` | Application-time SDK: Core composition, Shared, Governance, Execution, and Control Plane capabilities |
| `aigp-agentic-harness-delivery` | `agentic_harness_delivery` | Deployment, IAM, CI, and CD |
| `aigp-agentic-harness-testing` | `agentic_harness_testing` | Local-first certification, evidence, lifecycle, and live-probe tooling |

All three are versioned together. Delivery and Testing require the exact
matching Runtime release. Publication remains fail-closed in
[`release/package-topology.toml`](release/package-topology.toml) until the
private artifact repository is configured.

“Runtime distribution” here means the SDK installed into a running
application; it does not mean one hosting service. The actual AgentCore
hosting/invocation capability is
`agentic_harness.execution.runtime.agentcore`. It owns request adaptation,
runtime specifications, host controls, invocation, and typed failures while
routing, orchestration, deployment, and application logic remain elsewhere.

Start with:

- [Capability index](docs/README.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Overall flows](docs/FLOW.md)
- [Adoption patterns](docs/ADOPTION.md)
- [Release and publication model](release/README.md)

Target design: the [platform planes page](../docs/platform-planes.html) shows
how these blueprints serve the four planes and five personas, and the
[implementation plan](../docs/ROADMAP.md) (section 5.7) lists
which blueprints are used in demo, in prod and by use cases, and the change
each needs. Every model, tool and A2A call goes through the shared Gateway in
demo and prod; retrieval (RAG) is a Gateway tool; durable runs use a Step
Functions backend, with Temporal Cloud or self-run Temporal on the roadmap.

## Source and documentation layout

```text
sdk/
├── runtime/src/agentic_harness/
│   ├── core/
│   ├── shared/
│   ├── governance/
│   ├── execution/
│   └── control_plane/
├── delivery/src/agentic_harness_delivery/
└── testing/src/agentic_harness_testing/

blueprints/
├── shared/          capability docs, certification manifests
├── governance/      capability docs, certification manifests
├── execution/       capability docs, certification manifests
├── control_plane/   capability docs, certification manifests
├── delivery/        capability docs, certification manifests
└── testing/         reusable testing-suite tests and documentation
```

`sdk/` owns publishable Python source. `blueprints/` owns the reviewable
capability documentation, demos, architecture, best practices, and
certification manifests. Every manifest fingerprints both its ownership folder
and canonical SDK source, so consolidated packaging does not weaken
capability-level change detection.

There is intentionally no separate `libs/` tree. The three installable
distributions are the libraries, while `agentic_harness.shared` is the
dependency-light foundation inside the Runtime distribution. New reusable code
must be placed with the capability that owns its contract; only primitives
needed across capability domains belong in Shared.

## Dependency direction

```text
Shared
  ↓
Governance
  ↓
Execution
  ↓
Control Plane

Delivery may consume Runtime contracts.
Testing may consume Runtime and Delivery.
Runtime must never import Delivery, Testing, or an application.
```

The canonical catalog distinguishes:

- `package_requires`: hard source-level capability dependencies;
- `profile_requires`: dependencies needed for a coherent adoption profile; and
- `integrates_with`: optional, application-wired seams.

The distribution is consolidated; ownership is not. APIs remain under their
owning namespace, for example:

```python
from agentic_harness.shared.identity import IdentityContext
from agentic_harness.governance.policies import PolicyDecision
from agentic_harness.execution.cache import ExactCache
from agentic_harness.control_plane.routing import RoutingEngine
from agentic_harness_delivery.ci import CIProfile
```

## Adoption

Base consumers install the Runtime SDK and select a dependency-closed profile:

```toml
dependencies = ["aigp-agentic-harness==0.1.0"]
```

```python
from agentic_harness import HarnessApplication, build_profile

application = HarnessApplication(
    application="example-agent",
    profile=build_profile(
        "contracts", "config", "context", "identity", "observability", "prompts"
    ),
)
application.require_ready()
```

Provider SDKs are optional extras. The base installation includes the mandatory
typed contracts, configuration, and OpenTelemetry API needed by the Core
profile; AgentCore, AWS, OIDC, Temporal, Valkey, Gateway HTTP, and ADOT
integrations remain explicit extras.

An application that wants complete adoption installs
`aigp-agentic-harness[full]` and
`aigp-agentic-harness-delivery`, selects `FULL_PROFILE`, and maps every
capability to an application-owned adapter. Application policy, prompts, deployment
values, credentials, and business logic remain outside AIGP.

## Identity and observability

Identity and Observability are mandatory but independently owned. Contracts
provide neutral evidence envelopes; the consumer composes the bridge:

```text
verified IdentityContext ──▶ authorization and unsampled identity audit
           │
           └── purpose-separated safe references ──▶ JourneyContext
                                                       │
                                                       └── spans · logs · metrics
```

Journey, trace, baggage, and safe-reference values are never authorization
inputs. Durable and HITL continuations link traces by opaque references and
revalidate current authority before resumed effects.

## Packaging certification

The canonical PR profile runs an artifact-only gate:

```bash
uv run --no-sync python -m agentic_harness_testing.packaging \
  --repository-root . \
  --output build/packaging/harness \
  --report build/packaging/harness-proof.json
```

It builds wheels and sdists with workspace sources disabled, verifies wheel
allowlists and exact cross-distribution pins, checks `py.typed` and packaged
schemas, installs the three wheels into a clean environment, and proves imports
resolve outside the source checkout.

Legacy flat `agentic_*` imports and per-capability distributions are not part of
the canonical API.
