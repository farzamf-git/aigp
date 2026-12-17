# Boundaries

## Owned here

- AgentCore request-context adaptation and AWS trace-field mapping.
- Lazy sync/async `BedrockAgentCoreApp` hosting around an injected handler.
- Ordered, named reserved controls dispatched before the business handler.
- Direct `InvokeAgentRuntime` and `StopRuntimeSession` data-plane adaptation.
- Response-stream cleanup, byte bounds, and sanitized typed failures.
- Pure network, JWT, header, lifecycle, filesystem, environment, OTEL, and
  memory-binding specifications.
- Deterministic test doubles.
- Native asynchronous-task registration/completion for Runtime liveness.
- Dispatch of an already-selected AgentCore, Lambda, HTTPS-container, or local
  host through injected adapters.
- The Runtime-owned `AGENTCORE_RUNTIME_IMAGE`
  `DeployableImageRequirement`, including Dockerfile, platform, ownership, and
  required provenance build arguments.

## Owned elsewhere

| Concern | Owner |
| --- | --- |
| Invocation/session/response/trace/context value objects and ports | contracts |
| W3C extraction, injection, trusted baggage parsing and formatting | observability |
| Target discovery, versions, approval, catalog lifecycle | registry |
| Gateway routing, tool targets, Cedar enforcement, TPM/RPM | gateway and policies |
| Principal authentication, authorization, WAT/JWT issuance | identity |
| OTel SDK/exporters, spans, metrics, baggage policy | observability |
| Runtime image build, scan, signing, publication and release evidence | CI |
| Runtime creation/update, immutable image consumption, IAM roles, endpoints | deployment and IAM |
| Workflow retries, checkpoints, replay, Temporal | durable execution |
| Logical target selection and failover | routing |
| Memory storage, retrieval, curation, namespace policy | memory and application |
| Agent selection, domain handlers, payload schemas | application |

## Dependency rule

The core package imports `agentic-contracts`, `agentic-config`,
`agentic-observability`, and the standard library. boto3, botocore, and
`bedrock-agentcore` are optional lazy adapters. `agentic-health` is imported
only by `agentic_harness.execution.runtime.agentcore.integrations.health` when a consumer installs that
optional integration. Core context, hosting, invocation, specification,
configuration, and testing modules must not import application, gateway,
registry, identity, deployment, policy, health, or durable-execution packages.

Identity and observability integration occurs through callbacks returning
opaque identity values, safe evidence, journeys, or propagation carriers.
Health integration produces a generic `RuntimeControl`; the host does not own
health models or persistence. A memory binding is an opaque reference plus
AgentCore memory mode; it does not grant access to memory data.

The image requirement is declarative. Runtime must not import CI or call Docker,
ECR, Inspector, or Signer. CI consumes the shared contract after the adopter
selects and aggregates its desired capability images. That adapter may resolve
argument values, but it must not discard or replace Runtime's ownership and
required-argument declaration.

## Security boundary

Correlation and control values are not authorization. The package never logs payloads,
response bodies, headers, credentials, or identity objects. Runtime environment
specifications reject secret-like variable names, and the header allowlist
rejects credential-bearing HTTP headers.
