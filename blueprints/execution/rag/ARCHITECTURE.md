# Architecture

## Ownership model

RAG owns governed retrieval and corpus lifecycle semantics. It does not own the
identity provider, policy language, network gateway, model invocation, prompt
rendering, application business logic, infrastructure orchestration, or
observability backend.

Target (plan CTL-3, BLD-5): RAG is a retrieval tool behind the Gateway, not a separate layer. Control approves the tool and its data classification; Execution attaches it as a Gateway target. See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

```text
caller-controlled intent                 trusted host context
RAGToolRequest                           PrincipalIdentity + RunAuthority
          │                                         │
          └──────────────┬──────────────────────────┘
                         ▼
                KnowledgeToolExecutor
                         │
           authorize exact operation first
                         │
                         ▼
              TrustedRetrievalScope
                         │
                cache after authority
                         │
                         ▼
                 RetrievalPort
                  /            \
          providers/local   providers/bedrock_managed
                  \            /
                         ▼
               ProviderRetrievalResult
                         │
       normalize · validate · guard · sufficiency
                         │
                         ▼
             EvidenceSet + citations
                         │
            Context → Prompts → Inference
```

`EvidenceSet` is the terminal result of `knowledge.retrieve@v1`. Answer
generation is deliberately downstream.

## AWS native-connector path

Amazon Bedrock Managed Knowledge Bases is the reference provider. The preferred
production topology uses the native AgentCore Gateway target rather than adding
an unnecessary application runtime:

```text
authenticated caller
  → application agent/runtime
      contract validation
      current authority and exact target/tool policy
      verified ACL userContext when required
      traffic and FinOps budget
  → AgentCore Gateway
      fixed bedrock-knowledge-bases v1.0.0 / Retrieve target
      GATEWAY_IAM_ROLE credentials
      administrator-bound Knowledge Base and retrieval defaults
  → Bedrock Managed Knowledge Base Retrieve
  → application RAG controls
      provider normalization
      corpus/revision/tenant validation
      retrieved-content guardrails
      evidence and citation envelope
  → application Context/Prompt/Inference composition
```

An adopter may contribute RAG stages to the one shared Gateway
request/response interceptor dispatcher when those extensions are required.
The native connector does not itself provide AIGP normalization or
guardrails. Optional stages do not create competing interceptors and remain
stateless or idempotent because Gateway may retry an interceptor invocation.

The first release exposes non-streaming `Retrieve` only through the
`bedrock-knowledge-bases` connector version `1.0.0` and the `Retrieve`
configuration. Gateway fixes the Knowledge Base identifier and retrieval
configuration and exposes only the query text and optional verified
`userContext`; it does not derive `userContext` from IAM or expose
provider-native generation. `AgenticRetrieveStream` remains unsupported until
a server-side consumer can inspect and authorize every event before release.

## Portable facade path

Providers without a native Gateway connector use the same contracts behind an
explicit target:

```text
AgentCore Gateway
  → Runtime, Lambda, or EKS RAG target
  → KnowledgeToolExecutor
  → provider adapter
  → EvidenceSet
```

Direct SDK composition is allowed for local tests, batch jobs, and applications
without Gateway, but the host must inject equivalent Identity, Policy,
Guardrail, evidence, and observability controls. Direct mode is not a policy
bypass.

## Contracts

### Caller request

The request contains retrieval intent only:

```text
query
requested_corpus_alias
requested_purpose
requested_strategy
requested_results?
conversation_reference?
```

It cannot contain provider resource IDs, tenant or principal identifiers,
authority versions, unrestricted filters, credentials, role ARNs, guardrail
references, or provider request objects.

### Trusted scope

Only verified Identity and Policy integrations construct the trusted scope:

```text
security_domain_ref
principal_ref
authority_ref + authority_version + expiry
application / job / agent / workload refs
permitted_corpora
mandatory_filters
effective corpus / purpose / strategy
```

Caller intent and trusted effective values remain separate objects so untrusted
fields cannot become authorization inputs by accident.

### Content and evidence

```text
RetrievedContent                     RetrievedEvidence
transient bounded text/media         corpus + revision refs
classification and locale           source + chunk refs
ephemeral authorized handle          rank + score semantics
never durable by default             filter/policy/authority refs
                                      trace links and capability snapshot
```

Python cannot guarantee immediate erasure of immutable strings. The contract is
bounded handling, no default persistence, no telemetry serialization, and
process/session isolation where the classification requires it.

## Multi-tenancy

Isolation profiles are explicit capabilities:

| Profile | Required control |
| --- | --- |
| Shared public | Public, non-sensitive corpus and no implied private access |
| Shared internal | Authenticated application audience and one classification |
| Metadata partitioned | Mandatory trusted pre-retrieval tenant filters |
| Dedicated corpus | Dedicated provider target and lifecycle |
| Dedicated Knowledge Base | Physical isolation by tenant/security domain |
| Dedicated account | Account-level data-plane boundary |

Restricted Knowledge Bases must not mix ACL-aware and non-ACL data sources.
Materially different security domains, classification levels, or identity
namespaces use separate Gateway targets. A provider that cannot enforce
required pre-retrieval isolation fails capability admission.

## Lifecycle

Content and infrastructure revisions are distinct:

```text
content revision
  immutable source manifest
  same compatible Knowledge Base
  ingestion → verification → evaluation → activation

infrastructure revision
  new Knowledge Base and Gateway target
  incompatible parser/chunking/embedding/encryption/isolation/schema change
  deploy → certify → promote alias → drain → rollback window
```

Lifecycle state:

```text
DRAFT
  → CLASSIFYING
  → QUARANTINED | VALIDATED
  → INGESTING
  → VERIFYING
  → READY
  → ACTIVE
  → DEPRECATED
  → TOMBSTONED
```

Activation requires ingestion reconciliation, source-manifest integrity,
tenancy/security checks, golden retrieval quality, leakage tests, citation
validation, freshness checks, evaluation gates, required approval, and an
available rollback target.

## Cross-capability composition

| Capability | RAG integration |
| --- | --- |
| Contracts | Versioned API/MCP/tool/structured-output schemas and extension registry |
| Config | Provider-neutral desired state and generated resource-reference overlays |
| Identity | Verified principal/agent/workload/runtime/job and current authority |
| Policies | Corpus, operation, purpose, target, and security-domain authorization |
| Gateway | Authentication, target admission, hidden parameters, traffic policy |
| Registry | Descriptive tool/provider/corpus/revision/capability metadata |
| Routing | Selects among already-authorized candidates only |
| Cache | Avoids retrieval after current authority validation |
| Guardrails | Screens query, retrieved evidence, generated output, and grounding |
| Context | Converts accepted evidence to bounded destination-specific fragments |
| Prompts | Owns grounded-generation prompt artifacts and abstention instructions |
| Inference | Generates only after context compilation |
| Memory | Holds working/curated experience; never replaces authoritative corpora |
| Orchestration | Coordinates bounded decomposition and verification |
| Durable | Resumes ingestion, activation, rollback, and deletion |
| HITL | Approves high-risk activation and governed overrides |
| Evaluation | Measures retrieval, grounding, security, and operations |
| FinOps | Reserves and records ingestion/retrieval/reranking/generation budgets |
| Health | Reports provider, ingestion, freshness, activation, and coherence health |
| Observability | Correlates content-free operational evidence |
| IAM/Delivery | Supplies least-privilege fragments and application-owned resources |

## Observability

The journey correlates, but does not falsely claim one physical span crosses
every AWS-managed boundary:

```text
rag.tool
  → rag.authorize
  → rag.cache
  → rag.gateway.invoke
  → rag.provider.retrieve
  → rag.evidence.validate
  → rag.guard
  → rag.context.compile
  → rag.answer.verify
```

Safe fields are opaque corpus/revision/provider/policy/authority/target/job
references, strategy, counts, score buckets, cache outcome, filter digest,
citation count, abstention reason, latency, and normalized cost. Raw queries,
content, tokens, direct identities, provider payloads, and PII-bearing URIs are
forbidden telemetry.

CloudTrail data events for Knowledge Base retrieval require explicit advanced
event selectors; management-event logging alone is not sufficient.
