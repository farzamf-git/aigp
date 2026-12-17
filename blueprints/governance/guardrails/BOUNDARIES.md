# Boundaries

## Owns

- Deterministic safety mechanisms and detector registry.
- Guardrail-specific policy composition and invalid-combination validation.
- Bedrock `ApplyGuardrail`, Converse binding, intervention normalization, and
  account-enforcement API adapters.
- Direct `InvokeGuardrailChecks` adapter for local probes and non-Gateway
  integration boundaries.
- Generic AgentCore Policy Guardrail promotion invariants and native metric
  evidence; consumers inject transport, rejection semantics, exact policy
  names/action group, and synthetic canaries.
- Bedrock Guardrail lifecycle through an injected deployment interface.
- AgentCore Policy safety-check descriptors.
- Payload-free safety evidence production.

## Does not own

- Generic schemas/protocols: `agentic-contracts`.
- Settings loading/overlay/environment precedence: `agentic-config`.
- User, workload, agent, tool, or delegated identity: `agentic-identity`.
- IAM/Cedar authorization decisions and policy effect/lifecycle:
  `agentic-iam` and `agentic-policies`.
- Network interception, authentication, targets, or routing:
  `agentic-gateway` and `agentic-routing`.
- Prompt lifecycle: `agentic-prompts`.
- Telemetry transport, log groups, traces, dashboards, or audit storage:
  `agentic-observability`.
- Human decisions: `agentic-hitl`.
- Consumer denied-topic text or domain-specific PII posture: the Consumer app.

## Dependencies

Hard requirements are `agentic-contracts`, `agentic-config`, and the standard
library. boto3 is lazy and used only by the managed runtime path. Deployment,
Gateway, Policies, Registry, Observability, and Consumer are injected or consume
this package; Guardrails never imports them. The regional account-enforcement
singleton is a deployment-owned reference, not Gateway state.

## Compatibility exports

The pre-refactor flat modules remain as import-only re-exports because external
applications may already consume them. They contain no implementation and are
not valid ownership locations for new code.

## Certification ownership

Guardrails owns proof of detector behavior, supported composition, contract
shape, configuration inheritance, and payload-free evidence emission. It does
not claim downstream Inference, Gateway, Policies, Routing, or Deployment
edges; each consumer certifies its own use of Guardrails.
