# Agentic Contracts

Provider-neutral ownership modules for the contracts that cross component,
public-interface, agent, context, evidence, and guardrail boundaries.

## What it does

- Defines strict shared schemas and versioned component/interface contracts.
- Projects one canonical interface into API, MCP, tool, and structured-output
  definitions.
- Validates typed A2A handoffs and least-privilege delegated context.
- Provides compatibility analysis and privacy-safe evidence ports without
  owning domain data, transport, identity, observability, or cloud clients.

## Certification

[`certification/manifest.json`](certification/manifest.json) registers
deterministic local, architecture, and public-contract probes with the reusable
Testing capability. Contracts has no provider integration edge because it is the
provider-neutral shared foundation. The manifest contains no application
imports, runtime hooks, AWS calls, model calls, or deployment behavior.

> **Adoption status:** foundational library. It defines shared schema
> conventions and the contracts between components; it carries no domain data
> and no AWS/model dependencies.

## What it provides

- **Base schemas** (`agentic_harness.shared.contracts.schema`)
  - `ImmutableSchema` — frozen, `extra="forbid"` value-object base.
  - `BaseSchema` — mutable, strict base for evolving records.
  - `ExtractedValue[T]` — generic value + confidence wrapper.
  - `ConfidenceLevel`, `ApprovalStatus` — reusable enums.
  - `MockConfig` — simulated-service behavior config.
- **Component contracts** (`agentic_harness.shared.contracts.components`)
  - `ContractKind`, `ComponentContract`, `ContractEnvelope` — typed, versioned
    interfaces for agent↔agent, agent↔tool, tool↔API boundaries.
- **Typed agent handoffs** (`agentic_harness.shared.contracts.agents`)
  - `AgentInvocation` — strict, versioned invocation metadata with a contract
    reference, correlation/causation ids, opaque identity references, bounded
    context metadata, and a domain-owned payload.
  - `AgentSuccess`, `AgentError`, `AgentNeedsInput`, `AgentAcceptedAsync` — a
    discriminated outcome taxonomy validated through `validate_agent_outcome`.
- **Application extension point** (`agentic_harness.shared.contracts.agents.bindings`)
  - `BoundAgentContract` — binds the generic invocation/outcome protocol to
    application-owned Pydantic request and result models, validating both sides
    and their correlation metadata.
  - `AgentContractCatalog` — fail-closed lookup by versioned reference, active
    name, or target; duplicate/ambiguous bindings are rejected.
- **Interface and structured-output contracts** (`agentic_harness.shared.contracts.interfaces`)
  - `InterfaceContract` — one strict, versioned operation projected into
    OpenAPI, MCP tool, generic tool, or model structured-output schemas,
    including standard MCP behavior hints.
  - `BoundInterfaceContract` — runtime input/output validation using the
    application-owned Pydantic models that produced the published schemas.
  - `ContractCatalog` and `compare_contracts` — unique registration,
    semantic-operation grouping, generated manifests, and CI compatibility
    evidence.
- **Guardrail contract** (`agentic_harness.shared.contracts.guardrails`)
  - `Guardrail` protocol, `GuardrailPlane`, `GuardrailStage`, `PromptBinding`,
    `GuardrailSpec`, `GuardrailResult` — the contract every guardrail engine
    implements, including its optional binding to a prompt (or prompt section).
- **Context firewall** (`agentic_harness.shared.contracts.context`)
  - `ContextContract`, `ContextFirewall`, `ContextLeakageError` — a generic
    least-privilege scoped-context validator; the host injects its per-component
    top-level/nested allowlists, optional byte/token budgets, and optional PII
  scanner. Structured findings contain paths and counts, never field values.
- **Evidence contracts** (`agentic_harness.shared.contracts.evidence`)
  - Immutable safe references, bounded evidence envelopes, schema-version
    negotiation, integration status, and structural telemetry/audit ports.
- **Inference contracts** (`agentic_harness.shared.contracts.inference`)
  - Provider-neutral endpoint/API/target/invocation/response/usage schemas and
    synchronous/streaming invocation ports. Routing selects these values;
    provider adapters implement them.

## Internal ownership

```text
components/  definitions + envelopes
interfaces/  definitions + bindings + catalog + compatibility + projections
agents/      messages + bindings + catalog
context/     contracts + findings + firewall
evidence/    models + versioning + ports
guardrails/  contracts
inference/   endpoint/API invocation models + ports
```

Package-root imports remain the stable SDK. Former flat imports such as
`agentic_harness.shared.contracts.protocols` and `agentic_harness.shared.contracts.handoffs` remain explicit
compatibility facades while new internal code uses the ownership modules.

## Install / use

This capability is part of the Runtime SDK; installed Python imports are
`agentic_harness.shared.contracts.*`.

```python
from agentic_harness.shared.contracts import (
    AgentContractCatalog,
    AgentInvocation,
    BoundAgentContract,
    ComponentContract,
    ContractKind,
    ContextContract,
    ContextFirewall,
    Guardrail,
    GuardrailPlane,
    ImmutableSchema,
    InterfaceContract,
    InterfaceKind,
)

# Domain models inherit the shared base.
class ApplicationData(ImmutableSchema):
    ...

# The app supplies its per-agent allowlists; the mechanism is generic.
firewall = ContextFirewall(
    {"eligibility": {"financial", "employment", "credit_score"}},
    pii_scanner=my_pii_scanner,
)
firewall.validate("eligibility", scoped_context)  # raises on leakage

# Nested paths constrain only the roots explicitly named in allowed_paths.
firewall = ContextFirewall(
    {
        "triage": ContextContract(
            "triage",
            {"ticket_ref", "features"},
            allowed_paths={"features.category", "features.severity"},
            max_serialized_bytes=16_384,
            max_estimated_tokens=2_000,
        )
    }
)

# Identity is propagated only as opaque SafeReference values.
invocation = AgentInvocation(
    invocation_id="inv_01k59z2v",
    contract_ref="support.triage@v1",
    correlation_id="corr_01k59z2v",
    source="support.router",
    target="support.triage",
    identity_references=(principal_ref,),
    payload={"ticket_ref": "ticket_123"},
)

# Extend the reusable protocol with application-owned domain models.
triage_handoff = BoundAgentContract(
    ComponentContract(
        name="support.triage",
        kind=ContractKind.AGENT_TO_AGENT,
        source="support.router",
        target="support.triage",
        input_schema_ref="support.Ticket@v1",
        output_schema_ref="support.Triage@v1",
    ),
    input_model=Ticket,
    output_model=Triage,
)
catalog = AgentContractCatalog((triage_handoff,))
typed_invocation = triage_handoff.invocation(
    {"ticket_ref": "ticket_123"},
    invocation_id="inv_01k59z2v",
    correlation_id="corr_01k59z2v",
)

# The app owns Ticket/Triage. Contracts owns strict projections and versioning.
triage = InterfaceContract.from_models(
    contract_id="support.triage",
    semantic_operation="support.triage",
    name="triageTicket",
    summary="Triage a support ticket",
    description="Return a strict, versioned triage result.",
    kinds=(InterfaceKind.API, InterfaceKind.MCP_TOOL, InterfaceKind.STRUCTURED_OUTPUT),
    input_model=Ticket,
    output_model=Triage,
)
```

Focused ownership imports are also supported:

```python
from agentic_harness.shared.contracts.agents import AgentInvocation, BoundAgentContract
from agentic_harness.shared.contracts.context import ContextContract, ContextFirewall
from agentic_harness.shared.contracts.interfaces import InterfaceContract, compare_contracts
```

## Dependency rule

`agentic_harness.shared.contracts` depends only on `pydantic` and the standard library. It must
not import `app`, `agentic`, `tools`, `deploy`, `scripts`, root `utils`, or any
other AIGP capability. Everything else may depend on it.

See [ARCHITECTURE.md](ARCHITECTURE.md), [DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and [BEST_PRACTICES.md](BEST_PRACTICES.md).
