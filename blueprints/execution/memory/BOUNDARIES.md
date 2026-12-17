# Boundaries

## In scope

- Short-term event and long-term record models/protocols.
- Event, record, retrieval, update, and deletion AgentCore data-plane adapters.
- No-op and in-memory provider implementations.
- Namespace/template validation.
- Off, shadow, and advisory retrieval policies.
- Revision-ledger protocol plus in-memory and DynamoDB adapters.
- Revision-safe, idempotent publication workflow.
- Provider-neutral consistency-barrier contracts.
- AgentCore acknowledged-write visibility and acknowledged-delete absence
  confirmation.
- Semantic, summary, user-preference, episodic, and custom AgentCore resource
  strategy specifications and serializers.
- Optional host event/span hooks and typed errors.
- An optional provider-neutral authorization/evidence wrapper.
- Typed operation/resource authorization requests and provider-neutral
  tenant/actor/session isolation.
- Opaque journey/identity evidence for read, write, and revision events.

## Out of scope

| Concern | Owner |
|---|---|
| What domain facts, decisions, corrections, or episodes should be remembered | host application curation |
| Approval workflows and human-review policy | host application / HITL module |
| Authoritative domain state | application database and domain services |
| Principal resolution, authorization, and namespace IAM | identity, IAM, and host composition |
| Prompt rendering, trust labels, and injection defenses for retrieved memory | prompt and guardrail modules |
| Creating KMS keys, IAM roles, DynamoDB tables, streams, or Memory resources in a deployment | deployment/IaC |
| OpenTelemetry setup, exporters, sampling, logging, and metric backends | observability module |
| Model invocation used by custom memory strategies | AgentCore and inference configuration |

## Dependency constraints

`agentic_harness.execution.memory` may import the standard library, Pydantic,
`agentic_harness.shared.contracts`, `agentic_harness.shared.config`, and `agentic_harness.shared.aws` for explicit shared
AWS client construction. boto3 may be imported lazily as an ambient fallback
inside AWS adapters. It must not import `app`,
consumer schemas, settings, deployment, tools, identity, guardrails, prompts,
runtime, or an observability implementation.

## Integration seams

- The application maps approved domain candidates to `MemoryRecordDraft`.
- Identity/IAM supplies actor IDs, namespace values, client credentials, and
  resource policies.
- Observability supplies event/span callbacks.
- Identity supplies an injected authorizer and opaque evidence context; Memory
  does not import or instantiate Identity.
- External IdPs are optional. Cognito, Entra ID, another OIDC provider,
  AgentCore Identity, and local workload identity all map into the same
  `MemoryAccessContext` and `MemoryAuthorizationRequest` contracts.
- Deployment consumes `MemoryResourceSpec` or its serialized request when
  provisioning resources.
- Runtime may append short-term events, but it does not own long-term curation.
- Lifecycle accepts a `MemoryConsistencyBarrier`; the AgentCore provider owns
  its bounded delete retries, absence polling, and provider-error
  interpretation. The application owns budget selection through the injected
  `MemoryConsistencyPolicy`; `MemoryPublisher` must not duplicate that retry
  authority when a barrier is present.
