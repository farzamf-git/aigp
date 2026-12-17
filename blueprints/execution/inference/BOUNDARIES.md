# Boundaries

## Owns

- Model/API/endpoint capability catalog.
- Request normalization and explicit output-token validation.
- Provider adapters for Bedrock Runtime and Bedrock Mantle compatible APIs.
- Exact-target dispatch and normalized response/usage models.
- Privacy-safe inference telemetry seams.
- Bedrock-specific client aliases over the shared AWS client foundation.

## Depends on

- `agentic-contracts` for provider-neutral inference contracts and ports.
- `agentic-config` for reusable settings.
- `agentic-aws` for regional AWS clients and retry policy.
- `agentic-guardrails` for the model guardrail outcome.
- `agentic-observability` for default content-free telemetry.

## Integrates with

- `agentic-gateway` through an injected callable/port. It is not a hard package
  dependency.
- Routing, Identity, Policies, Registry, Prompts, Cache, FinOps, Health, and
  Evaluation through consumer composition.

## Does not own

- Target selection, failover chains, retries across targets, or circuit breakers.
- Authentication, authorization, Cedar policy, OBO, workload identity, or quotas.
- Gateway HTTP/SigV4 transport or wire-format translation.
- Prompt lifecycle, semantic/exact cache policy, budgets, pricing, or registry.
- Application configuration, consumer logic, credentials, or payload logging.

## Forbidden dependencies

AIGP code never imports `app`, `agentic`, `configs`, `deploy`, `ops`,
`scripts`, `tools`, or root `utils`. Provider credentials and bearer tokens are
not accepted as evidence.
