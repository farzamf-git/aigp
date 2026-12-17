# Agentic RAG

An application-neutral retrieval-augmented generation capability for governed
agent systems. It treats retrieval as an explicit, authorized tool operation
that returns bounded evidence and citations; answer generation remains a
separate composition of Context, Prompts, Inference, Contracts, and Guardrails.

Target (plan CTL-3, BLD-5): RAG is a retrieval tool behind the Gateway, not a separate layer. Control approves the tool and its data classification as a catalog tool entry, and Execution attaches it as a Gateway target. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## What it does

- Defines provider-neutral corpus, revision, retrieval, trusted-scope,
  evidence, citation, ingestion, lifecycle, and failure contracts.
- Authorizes the exact corpus, purpose, strategy, actor, and target before any
  cache lookup or provider call.
- Normalizes managed and custom retrieval providers behind capability-specific
  ports without exposing provider resource identifiers to callers.
- Separates transient retrieved content from durable, privacy-safe operational
  evidence.
- Enforces tenant isolation, trusted server-side filters, citation integrity,
  freshness, sufficiency, abstention, and revision-safe activation.
- Integrates with Gateway, Identity, Policies, Guardrails, Cache, Context,
  Prompts, Inference, Registry, Routing, Durable, HITL, Evaluation, FinOps,
  Health, Observability, Config, IAM, and Delivery without absorbing their
  responsibilities.
- Provides Amazon Bedrock Managed Knowledge Bases as the AWS reference
  provider while keeping the public API provider-neutral.
- Projects already-authorized `EvidenceSet` results through an optional Context
  source adapter while retaining exact authority-revision matching and RAG
  ownership of corpora, filters, retrieval, citations, and abstention.

## Canonical request flow

```text
authenticated caller
  → knowledge.retrieve@v1
  → current identity and authority
  → exact corpus/purpose/target authorization
  → trusted scope and mandatory filters
  → authorized cache decision
  → provider retrieval
  → response normalization and evidence validation
  → retrieved-content guardrails and context firewall
  → EvidenceSet + citations or explicit abstention
```

The application may then pass accepted evidence through Context Compilation,
Prompt Management, Inference, and structured-output validation. Retrieval never
silently invokes a model or turns evidence into authority.

## Public capability shape

The public namespace is `agentic_harness.execution.rag`. Applications should
import from that root surface or from the ownership package that defines the
contract. Provider internals and native AWS request objects are not public
application dependencies.

```text
agentic_harness.execution.rag/
├── contracts/    corpus, scope, retrieval, evidence, citation, lifecycle
├── tools/        knowledge.retrieve contract and executor
├── ingestion/    source manifests and revision transitions
├── retrieval/    governance, validation, sufficiency, abstention
├── providers/    small capability ports and provider adapters
├── integrations/ typed composition profiles and content-free events
└── testing/      provider conformance and deterministic fixtures
```

The first certified release is non-streaming and retrieval-only at the provider
boundary. `RetrieveAndGenerate`, provider-native answer generation, and
agentic/multi-hop streaming are separate future capabilities and must not be
silently enabled or downgraded.

## AWS reference architecture

For Amazon Bedrock Managed Knowledge Bases, the preferred production path is:

```text
application Identity/Policy controls
  → AgentCore Gateway
  → native bedrock-knowledge-bases v1.0.0 / Retrieve target
  → Bedrock Managed Knowledge Base
  → application normalization, guardrails, and canonical EvidenceSet
```

Gateway fixes the Knowledge Base target, hides protected parameters, forces
retrieval-only behavior, and remains the authenticated network and policy
boundary. When ACL-aware retrieval requires `userContext`, the application
derives it from verified Identity and Policy state and supplies only that
bounded value; Gateway does not infer it from the caller's IAM identity. A
governed Runtime/Lambda/EKS facade is retained for providers without a safe
native connector.

Shared Gateway interceptors are optional composition extensions, not an
assumed property of the native connector. An adopter that attaches them uses
the one shared dispatcher and keeps the stages stateless and idempotent.

The editable architecture source and rendered assets are:

- [governed-retrieval.drawio](architecture/governed-retrieval.drawio)
- [governed-retrieval.svg](architecture/governed-retrieval.svg)
- [governed-retrieval.png](architecture/governed-retrieval.png)

## Application adoption

An adopting application supplies:

- corpus aliases, source ownership, metadata extensions, and classifications;
- allowed purposes, agents, locales, modalities, and isolation profiles;
- retrieval, citation, abstention, freshness, and evaluation thresholds;
- provider and deployment references through Config overlays;
- Identity and Policy adapters;
- grounded prompts and business-specific output contracts;
- deployment resources and live certification evidence.

It does not import Bedrock SDKs, native Gateway connector payloads, or provider
internals. It must not place provider IDs, IAM role ARNs, credentials, tenant
IDs, ACL filters, guardrail IDs, or prompt templates in caller-controlled tool
requests.

## Documentation

- [Architecture](ARCHITECTURE.md)
- [Boundaries](BOUNDARIES.md)
- [Design principles](DESIGN_PRINCIPLES.md)
- [Best practices](BEST_PRACTICES.md)
- [Certification](CERTIFICATION.md)
