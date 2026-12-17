# AIGP adoption patterns

The package examples target the pending coordinated SDK 0.4.2 patch. Install
that version only after its signed artifacts and release receipt are published.
Existing signed 0.4.1 assets remain immutable. Distribution versions do not
automatically replace independently approved schema, builder or publisher refs.

## Rules

1. Every consumer adopts contracts, configuration, context compilation,
   identity, observability, and prompt management.
2. Install the Runtime SDK once, then select a dependency-closed capability
   profile and only the provider extras required by the chosen adapters.
3. Declare the selected profile in application code and validate it before
   serving traffic.
4. Import APIs from the capability that owns them. Do not build a second facade
   that hides identity, policy, cache, routing, or transport boundaries.
5. Import reusable feature settings from the owning capability's `config`
   module. `agentic_harness.shared.config` owns only the common model, YAML/environment loading,
   AWS environment, reference-overlay, path, and secret-resolution toolkit.
6. Keep environment values and credentials in the consumer's configuration and
   secret stores. AIGP packages accept typed config, clients, and protocols.
7. The consumer owns domain policy. For example, an application owns its
   eligibility
   rules and memory curation; AIGP owns reusable enforcement mechanics.
8. Identity and Observability remain independently usable. A consumer that
   selects both wires their package-neutral evidence bridge explicitly.
9. External IdP integration is optional. Local/API-key and trusted-workload
   profiles must produce the same normalized identity/evidence contracts.

## How a use case joins AIGP (target)

Target (plan BLD-1, BLD-3, EXE-1): adopting the SDK is not the same as joining
the AIGP platform. In the target design a Builder joins a use case through
Console › Onboard a build: create the use case in a spoke, point at the
repository, prove compliance against the hub and spoke bundles, and submit a
signed package that carries a signed hook-up kit (template, parameters, IAM and
KMS policies, lint and guard results, digests). Build does not write the
application's code. The Executor then runs Deploy lifecycle: a deterministic
per-stage hook-up flow on Step Functions, within one signed window (default
4 h in prod, 8 h in demo). Every model, tool and A2A call goes through the
shared Gateway, in demo and prod; retrieval (RAG) is one Gateway tool. See the
[platform planes page](../../docs/platform-planes.html) and the
[implementation plan](../../docs/ROADMAP.md).

## Base adoption

The base distribution installs the mandatory foundation:

```toml
dependencies = ["aigp-agentic-harness==0.4.2"]
```

```python
from agentic_harness import CORE_PROFILE, HarnessApplication, HarnessComposition

HARNESS = HarnessApplication(application="my-agent", profile=CORE_PROFILE)
COMPOSITION = HarnessComposition(HARNESS)
HARNESS.require_ready()
```

`agentic_harness` is the composition core. It owns capability definitions,
dependency-closed profiles, progressive adoption evidence, typed integration
registration, and framework-neutral execution scope. It does not re-export
capability services or act as a dependency-injection container.

## Capability-owned configuration

The consumer aggregates settings, but each AIGP package owns its reusable feature
model and validation:

```python
from agentic_harness.shared.config import AwsEnvironment, ConfigModel, load_yaml
from agentic_harness.control_plane.gateway.config import BaseGatewayConfig
from agentic_harness.shared.context.config import BaseContextCompilationConfig
from agentic_harness.shared.identity.config import BaseAuthConfig
from agentic_harness.shared.observability.config import BaseObservabilityConfig
from agentic_harness.shared.prompts.config import BasePromptGovernanceConfig


class ExampleGatewayConfig(BaseGatewayConfig):
    """Consumer defaults and deployment references for the reusable Gateway."""
```

The same pattern applies to Cache, CI, CD, Deployment, Durable Execution,
Evaluation, FinOps, Guardrails, Health, HITL, Memory, Routing, and Runtime. This
keeps common loading mechanics in `agentic_harness.shared.config`, reusable feature constraints
beside their implementation, and consumer-specific defaults in
`example-agent:src/example_application/configs/settings.py`.

## Capability-group adoption

Profiles select coherent capability groups; provider extras select third-party
SDKs:

```toml
dependencies = [
  "aigp-agentic-harness[aws,agentcore,observability]",
]
```

```python
from agentic_harness import HarnessApplication, build_profile

HARNESS = HarnessApplication(
    application="tool-using-agent",
    profile=build_profile("governance", "execution", "control_plane"),
)
HARNESS.require_ready()
```

## A-la-carte adoption

An application may select one optional capability without coordinating
per-capability distribution versions:

```toml
dependencies = [
  "aigp-agentic-harness[gateway]==0.4.2",
]
```

Declare the actual capability selection. `build_profile` adds hard package and
coherent-adoption requirements to the manifest; `require_ready` reports
anything the application has declared but failed to install:

```python
from agentic_harness import HarnessApplication, build_profile

HARNESS = HarnessApplication(
    application="routing-service",
    profile=build_profile("routing"),
)
HARNESS.require_ready()
```

The catalog distinguishes three relationships:

- `package_requires` mirrors hard Python imports and packaging dependencies.
- `profile_requires` closes a production-ready adoption profile even when the
  libraries communicate through protocols or application wiring.
- `integrates_with` documents optional injected seams and does not expand the
  selected installation.

For example, the Routing capability's source dependencies include Config,
Contracts, and Observability. Selecting its production profile additionally closes
Identity, Policies, Cache, Health, FinOps, Registry, Gateway, and Guardrails.
Optional inference integration remains an application choice.

Runtime illustrates the same rule: its capability code depends on Config and
Contracts. A production Runtime profile also selects Health, Identity,
Memory, Observability, and Orchestration, then the consumer installs those
adapters explicitly. Selecting Health does not make Runtime's host layer import
Health.

## Typed cross-package integrations

Profiles select packages; typed integration definitions describe application
wiring between selected packages. Required adapters fail closed during
composition validation:

```python
from agentic_harness import IntegrationDefinition

COMPOSITION.declare_integration(
    IntegrationDefinition(
        name="policy-decision-evidence",
        provider="policies",
        consumer="observability",
        required=True,
    )
)
COMPOSITION.integrations.register(
    "policy-decision-evidence",
    provider="policies",
    consumer="observability",
    adapter=policy_evidence_adapter,
)
COMPOSITION.integrations.require_valid()
```

Registration is lazy and application-owned. The provider and consumer remain
independently importable, and the composition core records only bounded adapter
metadata in its adoption manifest.

## Full adoption example

A consumer project can intentionally exercise the complete AIGP SDK:

```toml
dependencies = [
  "aigp-agentic-harness[full]==0.4.2",
  "aigp-agentic-harness-delivery==0.4.2",
]
```

`example-agent:src/example_application/app/blueprints.py` declares:

```python
from agentic_harness import FULL_PROFILE, HarnessApplication

EXAMPLE_HARNESS = HarnessApplication(application="example-agent", profile=FULL_PROFILE)
```

`example-agent:src/example_application/app/harness_composition.py` creates the
small composition root:

```python
from agentic_harness import HarnessComposition, IdentityObservabilityBridge

EXAMPLE_HARNESS_COMPOSITION = HarnessComposition(EXAMPLE_HARNESS)
EXAMPLE_HARNESS_COMPOSITION.register_identity_observability_bridge(
    bridge=IdentityObservabilityBridge(
        identity_provider=current_identity,
        evidence_projector=consumer_identity_evidence,
        evidence_scope=identity_evidence_scope,
    )
)
```

The same module maps every `FULL_PROFILE` capability to a concrete
application-owned adapter, records progressive installed/configured/wired
evidence, and exposes the versioned non-secret adoption manifest.
`example-agent:src/example_application/app/main.py` validates package
availability, exact adapter
coverage, minimum adoption stage, and required typed integrations before opening
the API listener. The application adopts all 27 capabilities through these
owned composition points:

| Domain | Example adoption |
| --- | --- |
| Shared | Schemas/context firewall, typed settings, governed context compilation, explicit AWS clients, identity wiring, E2E correlation, and versioned prompt registry. |
| Governance | Cedar/AgentCore policies, code/Bedrock guardrails, review APIs, privacy-safe AgentCore on-demand release evaluation plus batch campaigns, and budget/usage wiring. |
| Execution | AgentCore/local runtime hosts, normalized inference, shared five-phase graph, checkpoint/replay and optional secured Temporal, AgentCore/local memory, authorized citation-bearing RAG, and persistent exact/prompt/semantic cache. |
| Control-plane SDK domain (`control_plane`, not the AIGP Control plane) | One Gateway boundary, Registry-backed definitions, and semantic/complexity routing with fail-closed abstention and resilience. |
| Delivery | Native AWS CI/CD definitions, cryptographically verified immutable release handoff, exact deployable-digest application, deployment convergence, least-privilege IAM, health observation, rollback capture, and joined release/promotion/live-certification evidence. |

The manifest proves selection and packaging. Existing architecture and
repository tests prove dependency direction; capability-specific tests prove
the behavior behind each adoption seam. This proves implementation adoption, not
environment certification: each deployment must separately exercise the complete
CodePipeline release, promotion, post-deploy verification, and rollback path
before claiming the delivery domain is live-certified.

The full-profile example uses:

- one random opaque `journey_id` across API, MCP, Gateway, Runtime, routing,
  agents, models, tools, caches, memory, durable execution, HITL, and release;
- purpose-separated keyed references for principal, security domain,
  application, authority, policy session, agent, workload, runtime, and release;
- linked traces across asynchronous, durable, retry, and HITL boundaries;
- trusted identity only at authorization boundaries;
- fail-open operational telemetry plus independent, unsampled authorization
  audit; and
- CloudTrail solely for AWS API activity, joined by bounded request/resource
  references rather than treated as the application audit.

For local or isolated use, the same profile shape can substitute a trusted
local/API-key authenticator and in-memory/no-op exporters. Cognito, Entra ID, or
another OIDC provider can later replace the authentication adapter without
changing downstream capability APIs.

This ownership refactor changes Python module boundaries, configuration imports,
and composition evidence only. It does not add a hop, interceptor, AWS service,
VPC boundary, runtime, agent, queue, store, or alternate request path. The
consumer
continues to use the same API/MCP → Gateway → Runtime/agents/tools/models
topology.

## Canonical import convention

Canonical capability imports remain explicit and ownership-oriented:

```python
from agentic_harness import HarnessComposition, build_profile
from agentic_harness.shared.identity.config import BaseAuthConfig
from agentic_harness.shared.identity import IdentityService
from agentic_harness.control_plane.routing import RoutingEngine
```

Legacy flat imports and per-capability distributions are not supported. The
root package exports only stable composition primitives; capability APIs stay
under their owner-local modules.
