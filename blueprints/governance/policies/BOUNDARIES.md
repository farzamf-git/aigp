# Boundaries

## This capability owns

- Immutable Cedar, Dogwood temporal, generated-policy, policy-session,
  rate-limit, and governance-binding values.
- Exact AgentCore Gateway action rendering.
- Safe Cedar statement construction.
- Official Cedar CLI preflight schemas and decision tests.
- AgentCore policy-engine readiness, policy-generation, and owned-ID Gateway
  rate-limit adapters.
- Native policy-session headers and temporal telemetry vocabulary.
- Host temporal-history projection for internal/local/non-Gateway actions.
- Privacy-safe policy evidence.
- Typed integration seams and safe local/production profiles.

## Consumers own

- Concrete identities, authorizers, target contracts, Registry records, quotas,
  and business workflow rules.
- IAM/KMS permissions, credentials, and infrastructure lifecycle.
- Gateway creation, target wiring, cloud probes, and promotion approval.
- Durable record storage and application exception/status mapping.
- Business logs, dashboards, alarms, and retention configuration.

## Other capability ownership

| Capability | Owns | Policies consumes/provides |
| --- | --- | --- |
| Identity | Authentication, OBO/downscoping, trusted principal context | Consumes authorizer type and native context dimensions |
| Contracts | API/MCP/tool/A2A schemas and evidence envelopes | Validates stable policy refs; publishes evidence envelopes |
| Registry | Target inventory and metadata | Stores policy refs; never chooses or evaluates |
| Gateway | Authenticated network boundary and target transport | Consumes native policy association, session header, and rate definitions |
| Routing | Candidate selection and resilience | Carries policy refs; may not grant access |
| Orchestration | Step graph and action vocabulary | Supplies logical action mapping only for host fallback |
| Durable | Authoritative execution history | Supplies prior invocation records |
| Observability | Logs, traces, metrics, dashboards | Receives bounded outcomes and opaque references |

The package never owns JWT parsing, STS, target discovery, tool execution,
application-specific policy data, retry behavior, local throttling, credentials,
secrets, or principal storage.

## Enforcement boundary

Cedar, Dogwood temporal policy, and TPM/RPM are enforced natively by AgentCore
Gateway. The Policies capability does not wrap requests with a redundant
interceptor. Host temporal evaluation is limited to internal orchestration,
local execution, and non-Gateway actions. It must not re-evaluate a
Gateway-mediated MCP tool decision.

AgentCore Policy governs supported Gateway operations, including MCP tool
calls, AgentCore Runtime HTTP invocations, and inference/proxy action groups.
MCP prompts and resources remain outside tool-call enforcement and require
their own Gateway/application controls.

## Certification ownership

Policies certifies Cedar/Dogwood rendering, local validation, public contracts,
Identity dimension mapping, and evidence publication. It does not certify a
Gateway association, route choice, Registry projection, or deployment; those
consumer owners register their own integration probes.
