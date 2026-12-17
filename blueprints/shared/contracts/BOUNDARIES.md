# Boundaries

## Certification boundary

Contracts owns only its declarative capability manifest and deterministic
fixtures. The Testing capability owns manifest loading, adapter execution,
budgets, evidence, and reporting. Applications own adoption proofs. No runtime
Contracts module imports `agentic_harness_testing`.

## Owned by Contracts

- Strict immutable and mutable Pydantic base conventions.
- Versioned component definitions and payload-neutral envelopes.
- Canonical API, MCP, generic-tool, and structured-output definitions.
- Runtime bindings to application-owned input and output models.
- Interface catalogs and backward-compatibility reports.
- Typed A2A invocation and outcome messages.
- Application-extensible A2A bindings and target catalogs.
- Explicit context contracts, content-free findings, and fail-closed firewall.
- Privacy-safe evidence models, schema versioning, and structural sink ports.
- Framework-neutral guardrail protocol and metadata contracts.

## Owned elsewhere

| Concern | Owner |
|---|---|
| Domain request, result, and structured-output models | Consuming application |
| Consumer interface and A2A bindings | Consumer application |
| API, MCP, tool, or A2A transport | Gateway, runtime, and application adapters |
| Authentication, authorization, authority, and reference creation | Identity capability |
| Policy evaluation and Cedar policy content | Policies capability |
| PII, injection, and content enforcement engines | Guardrails capability |
| Contract publication and discovery | Registry capability |
| Prompt artifacts and prompt lifecycle | Prompts capability |
| Telemetry exporters, logs, traces, and evidence persistence | Observability and audit adapters |
| AWS/AgentCore schema adaptation | Owning Gateway or Registry integration |

## Integration seams

- **Gateway** consumes interface/component definitions and contract references;
  it owns authentication, policy enforcement, target invocation, and transport.
- **Registry** stores immutable serialized definitions; it does not own runtime
  Pydantic bindings.
- **Runtime/orchestration** validate typed A2A messages at both ends.
- **Identity** supplies `SafeReference` values and implements evidence ports;
  Contracts does not create opaque references.
- **Observability** records contract refs, correlation identifiers, findings,
  and evidence envelopes without receiving protected payload values.
- **Caching** should include contract versions in keys and must revalidate
  cached output against the current contract.
- **Evaluation** can validate traces and outputs against published contracts.
- **Guardrails** implement the `Guardrail` protocol; Contracts owns no engine.

## Non-goals

- No AWS, AgentCore, OpenTelemetry, database, model, HTTP, or MCP clients.
- No application business rules or consumer fields.
- No hidden schema selection from untrusted payload content.
- No transport retry, scheduling, persistence, or deployment behavior.
- No logging of prompt, payload, context, principal, or credential values.
