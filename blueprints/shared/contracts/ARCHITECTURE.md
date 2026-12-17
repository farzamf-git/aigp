# Architecture

`agentic_harness.shared.contracts` is the provider-neutral foundation of AIGP.
It defines boundary shapes and validation mechanics; it does not invoke models,
perform authorization, transport messages, or initialize cloud SDKs.

## Certification architecture

The declarative manifest under `certification/` fingerprints this capability
and names three adapter-owned probes: local behavior, repository architecture,
and public-contract conformance. The Testing capability resolves and executes
those adapters; Contracts does not import the testing engine or add a runtime
certification path.

## Ownership layout

```text
agentic_harness.shared.contracts/
├── schema.py
├── components/
│   ├── definitions.py
│   └── envelopes.py
├── interfaces/
│   ├── definitions.py
│   ├── bindings.py
│   ├── catalog.py
│   ├── compatibility.py
│   └── projections/
│       ├── openapi.py
│       ├── mcp.py
│       ├── tool.py
│       └── structured_output.py
├── agents/
│   ├── messages.py
│   ├── bindings.py
│   └── catalog.py
├── context/
│   ├── contracts.py
│   ├── findings.py
│   └── firewall.py
├── evidence/
│   ├── models.py
│   ├── versioning.py
│   └── ports.py
├── guardrails/
│   └── contracts.py
└── compatibility facades
    ├── protocols.py
    ├── handoffs.py
    ├── agent_contracts.py
    └── firewall.py
```

Package `__init__.py` files for `components`, `evidence`, and `guardrails` are
also compatibility facades for their former flat-module imports.

## Contract layers

```text
ComponentContract
    Declares a versioned topology boundary and schema references.

InterfaceContract
    Defines one public operation and its API/MCP/tool/output projections.

AgentInvocation + AgentOutcome
    Define the strict, framework-neutral A2A wire protocol.

BoundInterfaceContract / BoundAgentContract
    Bind application-owned Pydantic models to reusable definitions.

ContextContract + ContextFirewall
    Enforce explicit context disclosure and size/token budgets.

EvidenceEnvelope + ports
    Carry privacy-safe, versioned evidence without selecting a backend.
```

## Public interface flow

```text
Application Pydantic models
        │
        ▼
InterfaceContract.from_models
        │
        ├── OpenAPI projection
        ├── MCP projection
        ├── tool projection
        └── structured-output projection
        │
        ▼
BoundInterfaceContract validates runtime input/output
        │
        ▼
ContractCatalog + compare_contracts support publishing and CI
```

The canonical schema remains authoritative. Managed-service adapters may
mechanically down-project unsupported schema keywords, but target-side
validation still uses the canonical contract.

## Agent handoff flow

```text
Application input model
        │
        ▼
BoundAgentContract
        │ validates and serializes
        ▼
AgentInvocation
        │ contract_ref + correlation + safe identity refs
        ▼
AgentContractCatalog resolves expected target contract
        │
        ▼
Application handler
        │
        ▼
AgentOutcome
        │
        ▼
BoundAgentContract validates result and correlation
```

Natural language may be domain data, but it never determines routing,
authorization, outcome state, or schema selection.

## Context enforcement flow

```text
Scoped context
    │
    ▼
ContextContract.findings
    ├── top-level allowlist
    ├── nested path allowlist
    ├── serialized-byte budget
    └── estimated-token budget
    │
    ▼
ContextFirewall
    ├── fail closed by default
    ├── log content-free findings
    └── optional injected PII scanner
```

## Dependency direction

```text
standard library + pydantic
            │
            ▼
      agentic_harness.shared.contracts
            │
            ├── identity
            ├── observability
            ├── prompts
            ├── registry
            ├── gateway
            └── application-owned bindings
```

No module in this package imports another capability, application code, AWS SDK,
OpenTelemetry, an agent framework, or a transport implementation.

## Compatibility policy

Canonical internal imports use ownership modules such as:

```python
from agentic_harness.shared.contracts.interfaces import InterfaceContract
from agentic_harness.shared.contracts.agents import AgentInvocation
from agentic_harness.shared.contracts.context import ContextFirewall
```

Existing package-root and former flat-module imports remain supported through
explicit facades. The facades contain no implementation and can be retired only
in a separately announced breaking release.
