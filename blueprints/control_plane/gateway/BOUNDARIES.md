# Boundaries

## Owned here

- Immutable protocol-specific target definitions and invocation policy.
- Contract-kind compatibility and envelope checks.
- Exact identity authorization calls and safe identity-reference propagation.
- Native AgentCore authorization-mode selection and optional application
  preflight composition.
- SigV4 request assembly for the AgentCore data plane.
- MCP, Runtime, and inference request/response translation.
- HTTPS and body-size enforcement.
- Gateway operation spans, sanitized events, and bounded metrics.
- Stable references to reusable Cedar and native rate-limit policies.
- Typed 429/`Retry-After` handling without automatic replay.
- Deterministic signer/transport test doubles.
- Immutable tool metadata and deterministic task/capability/authorization
  intersection over already-advertised tools.
- Content-free tool-selection evidence and bounded exposure limits.

## Owned elsewhere

| Concern | Owner |
| --- | --- |
| Shared schema and component-contract vocabulary | `agentic-contracts` |
| Identity models, authorization policy, audit, AgentCore identity semantics | `agentic-identity` |
| Optional request/response interceptor Lambda implementation | `agentic-identity` extension + deployment |
| OTel SDK/exporters, CloudWatch alarms/dashboards, host enrichment | host + `agentic-observability` |
| Catalog, discovery, record approval, Agent Registry API calls | `agentic-registry` |
| Gateway/target creation, credentials providers, IAM, KMS, teardown | deployment and IAM modules |
| Model route selection and direct-Bedrock fallback | `agentic-inference` plus host adapter |
| Domain target catalog, tool names, API filters, application payload schemas | application |
| Task classification, capability vocabulary, and per-tool authorization decisions | host + identity/policy adapters |
| Guardrail policy and enforcement configuration | guardrails/deployment modules |
| Cedar content, identity dimensions, and traffic quotas | application + `agentic-policies` |

## Dependency rule

`agentic-gateway` may import `agentic-config`, `agentic-contracts`,
`agentic-identity`, `agentic-observability`, `agentic-policies`, `httpx`,
OpenTelemetry APIs transitively through the observability module, and the
standard library. It must not import application configuration, deployment,
registry, tool, or domain packages.

The registry may store `GatewayTargetDefinition.ref` as opaque metadata. Neither
module imports the other.

## Security boundary

The package accepts only HTTPS endpoints. It propagates allowlisted opaque
identity references and W3C context, then signs the complete request. It never
handles service-managed WAT values, creates credentials, logs headers/bodies, or
trusts correlation IDs as authorization.

It does not evaluate Cedar locally or maintain process-local distributed
counters. AgentCore remains the enforcement authority. Optional interceptors
are deployment extensions and are not required by the Gateway client.

Tool scoping does not discover registry records, classify user text, infer task
intent, interpret API filter syntax, or grant permissions. It only narrows the
candidate names supplied by AgentCore using immutable target metadata and an
injected authorization predicate.

## Certification ownership

Gateway owns its deterministic local, architecture, and public-contract probes.
The consuming application owns endpoint bindings and business assertions;
Deployment/IAM own disposable resources and cleanup; the Testing capability owns
execution, budgets, evidence, and retries. A live Gateway result is valid only
when it proves the managed authentication/policy boundary and is bound to the
current source and deployment fingerprints.
