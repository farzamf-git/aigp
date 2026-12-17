# Boundaries

## In scope

- Provider-neutral corpus, revision, ingestion, retrieval, trusted-scope,
  evidence, citation, health, lifecycle, and failure contracts.
- The versioned `knowledge.retrieve` tool contract and executor.
- Authorization-before-cache/provider ordering.
- Trusted server-side filter derivation and caller/trusted field separation.
- Tenant/security-domain isolation admission.
- Provider capability negotiation and truthfulness checks.
- Local provider and provider conformance fixtures.
- Bedrock Managed Knowledge Bases retrieval and native AgentCore Gateway
  binding adapters.
- Provider response normalization, provenance, freshness, sufficiency,
  citation, and abstention validation.
- Immutable source manifests, content revisions, infrastructure revisions,
  activation, rollback, deprecation, and tombstoning.
- Content-free events and optional host-supplied hooks.

## Out of scope

| Concern | Owner |
| --- | --- |
| Authentication, token validation, OBO, and principal resolution | Identity / Gateway |
| Authorization policy language and decision storage | Policies |
| Network ingress, target admission, TPM/RPM, and temporal budgets | Gateway |
| Tool, API, MCP, and structured-output base standards | Contracts |
| Prompt assembly and token budgeting | Context / Prompts |
| Model selection and invocation | Routing / Inference |
| Long-term conversational experience | Memory |
| Workflow scheduling and framework-specific graphs | Orchestration |
| Durable workflow engine and retries | Durable |
| Human task queue and review decisions | HITL |
| Evaluation framework and judges | Evaluation |
| Budgets and cost attribution | FinOps |
| Telemetry exporters and storage | Observability |
| IAM role creation and infrastructure deployment | IAM / Delivery |
| Application corpus content, metadata taxonomy, decisions, and business rules | Adopting application |

## Dependency constraints

Core contracts, governance, lifecycle, and local providers may import only the
standard library, Pydantic, and the declared shared AIGP foundations. They
must not import boto3, botocore, native Bedrock payload models, Gateway
deployment code, application modules, or observability SDKs.

AWS SDK imports belong only in the Bedrock provider and shared AWS integration
packages and remain optional/lazy. Installing the main distribution without a
Bedrock extra must preserve core and local-provider imports.

Applications import only the public RAG surface. They do not import provider
internals, native connector schemas, or AWS SDKs to use RAG.

## Security boundaries

- Callers express intent; verified integrations establish effective scope.
- A citation or previous result is not a bearer capability for later document
  access. Full-document and citation-content reads require fresh authorization,
  ACL validation, bounded response contracts, and separate audit evidence.
- Cache is consulted only after current authority validation.
- Registry describes targets and corpora but never authorizes or chooses.
- Routing selects only from the already-authorized candidate set.
- Retrieved content is untrusted evidence, never policy or executable
  instruction.
- Guardrails supplement deterministic authorization and validation; they never
  replace them.
- Provider-native generation and agentic streaming are not part of the first
  certified release.

## Failure posture

Fail closed for:

- missing or expired authority;
- unknown corpus alias or purpose;
- caller-supplied protected parameters;
- missing required provider capability;
- unsupported locale, modality, Region, or isolation profile;
- malformed or unrecognized provider results;
- missing mandatory metadata/ACL fields;
- tenant, corpus, source, or revision mismatch;
- stale/tombstoned evidence;
- unavailable request/response governance stage;
- citation integrity failure;
- lifecycle conflict or unverified activation.

Explicit abstention, rather than fabrication or threshold weakening, is the
default for insufficient, conflicting, stale, or unsafe evidence.

