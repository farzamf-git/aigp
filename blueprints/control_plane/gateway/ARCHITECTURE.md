# Architecture

## Configuration ownership

Gateway feature settings belong to `agentic_harness.control_plane.gateway.config`
(`BaseGatewayConfig`). Consumer subclasses and composes that reusable model in
`src/example_application/configs/settings.py`; `agentic-config` remains the shared loading and model
foundation rather than the owner of Gateway behavior.

## Data-plane composition

```mermaid
flowchart LR
    App[Application adapter] --> Client[AgenticGatewayClient]
    Client --> Contract[agentic-contracts]
    Client --> NativeIdentity[AgentCore Identity]
    Client -. optional application preflight .-> Identity[agentic-identity]
    Client --> Policy[AgentCore Policy]
    Client --> Telemetry[agentic-observability]
    Client --> Scope[Task-scoped tool selector]
    Client --> MCP[MCP transport]
    Client --> Runtime[Runtime transport]
    Client --> Inference[Inference transport]
    MCP --> Gateway[AgentCore Gateway]
    Runtime --> Gateway
    Inference --> Gateway
    Registry[agentic-registry] -. catalogs target ref .-> Client
```

The library deliberately composes existing AIGP capabilities:

1. A specialized target definition supplies the correct component-contract kind.
2. The invocation is wrapped in and checked against a `ContractEnvelope`.
3. The target's identity mode either delegates directly to native AgentCore
   enforcement or first runs an injected `IdentityService` domain preflight.
4. Safe identity references and active W3C trace/baggage context are injected.
5. The complete request is SigV4-signed for `bedrock-agentcore`.
6. A bounded HTTPS transport sends it with no automatic replay.
7. The result is parsed into a protocol-neutral application shape while spans
   and bounded metrics record the outcome.

For scoped MCP/API-derived tool discovery, the post-authorization
`tools/list` result is additionally narrowed:

```text
AgentCore-advertised tools
  ∩ target tool_names / declared metadata
  ∩ requested task tags
  ∩ requested capability tags
  ∩ injected per-tool authorization predicate
  ─────────────────────────────────────────────
  deterministic visible tool set
```

Every output is a member of the AgentCore-advertised input set. Predicate
exceptions deny the affected tool. A hard-limit breach rejects the whole
selection rather than truncating it, because truncation could make exposure
depend on incidental ordering. Selection evidence contains bounded counts and
flags only.

## Target model

`GatewayTargetDefinition` is the common immutable model. The protocol-specific
types constrain it further:

| Type | Protocol | Allowed contract |
| --- | --- | --- |
| `McpTargetDefinition` | `mcp` | `agent_to_tool`, `tool_to_api` |
| `RuntimeTargetDefinition` | `agentcore_runtime` | `agent_to_agent` |
| `ApiGatewayTargetDefinition` | `api` | `agent_to_api`, `tool_to_api` |
| `InferenceTargetDefinition` | `inference` | `agent_to_model` |

Definitions include identity, reference-only outbound credential policy,
invocation policy, and `agentic-policies` governance refs but no secret material.
MCP and API definitions may additionally declare immutable `ToolMetadata` and
an opt-in `ToolScopePolicy`. MCP `tool_names` continue to constrain the declared
set. API `tool_filters` remain opaque native deployment configuration; scoping
operates only on the names AgentCore advertises after applying them. Stable
`gateway-target:<name>@<version>` references are suitable for catalogs,
deployment plans, traces, and audit evidence.

## Package ownership

```text
client facade
  ├─ targets
  │    ├─ common contract + invocation policy
  │    ├─ credentials
  │    └─ mcp | runtime | api | inference
  ├─ integrations
  │    ├─ AgentCore Identity
  │    └─ AgentCore Policy
  ├─ transport
  │    ├─ wire
  │    ├─ signing
  │    └─ bounded HTTPS
  └─ observability
       └─ Gateway evidence and operation telemetry
```

Target folders own both their definition and protocol-specific client where a
client exists. API targets intentionally have no second HTTP client: AgentCore
projects imported API operations onto its MCP surface. `inference` is a target
kind, while its client owns the supported wire translations.

## Identity ordering

Authorization-mode selection precedes signing and transport:

```text
agentcore_native
  -> safe context propagation -> SigV4 -> AgentCore IAM/JWT + Identity + Policy

application_preflight_and_agentcore
  -> IdentityService exact action/resource decision
  -> safe context propagation -> SigV4 -> AgentCore IAM/JWT + Identity + Policy
```

Custom Gateway interceptors are optional extensions to the managed path, not an
extra layer introduced by this library. For MCP, API-derived tools, and
inference, only the AgentCore policy-session reference is propagated. Runtime
calls may additionally carry allowlisted job/application/authority references.
The service-managed workload access token is never read, set, logged, or
forwarded by this package.

## The call stack

`AgenticGatewayClient.call_tool` is the primary MCP data-plane entry.
`list_tools` and `call_tool` use `mcp._rpc`; runtime and inference calls use
their own transport implementations.

When task scoping is enabled, `list_tools` requires an injected authorization
predicate before making the discovery request. After `tools/list`, it calls
`select_task_scoped_tools`. Unscoped callers retain the existing discovery
behavior.

```text
AgenticGatewayClient.call_tool(tool_name, arguments, *, definition, identity, application_job_id)
└─ call_tool_sigv4(...)                                   # module function
   ├─ definition or _default_definition(tool_name, action="tool:invoke", side_effecting=True)
   ├─ _rpc(request={method: "tools/call", ...}, operation="mcp.call", resource_id=tool_name)
   │  ├─ mcp_endpoint_url(gateway_url)                    # HttpTransport.require_https -> GatewayTransportError
   │  ├─ resolve_identity(identity, identity_provider)    # explicit -> provider -> current_identity()
   │  ├─ authorize_target(definition, identity_service, identity, resource_id)   # BEFORE any I/O
   │  │     ├─ require_identity and none      -> raise GatewayAuthorizationError
   │  │     ├─ require_job_authority and none -> raise GatewayAuthorizationError
   │  │     ├─ application_preflight_and_agentcore + missing service -> GatewayAuthorizationError
   │  │     ├─ agentcore_native -> managed AgentCore boundary
   │  │     └─ identity_service.authorize(AuthorizationRequest(...))
   │  ├─ invocation_envelope(definition, request) -> definition.validate_envelope   # -> GatewayContractError
   │  ├─ json_body(envelope.payload)                      # -> GatewayProtocolError if not serializable
   │  └─ with correlation_for(application_job_id), gateway_operation(...):        # span + bounded metrics
   │     ├─ _headers(...)
   │     │     ├─ propagation_headers(definition, identity)     # policy-session / agentcore headers
   │     │     ├─ correlation_headers(...)                      # W3C traceparent + baggage
   │     │     └─ sign_gateway_request(signer, ...)             # SigV4 service "bedrock-agentcore"
   │     ├─ http.post(url, body, headers, timeout, max_request_bytes, max_response_bytes)   # injected HttpTransport
   │     │     ├─ body/response over limit -> raise GatewayTransportError
   │     │     └─ [status 429] -> GatewayThrottledError / [>=400] -> GatewayTransportError
   │     ├─ raise_for_gateway_status(response, ...)
   │     └─ _parse_mcp_response(content_type, text)             # JSON/SSE -> dict or GatewayProtocolError
   └─ _unwrap_result(rpc, tool_name)
      ├─ "error" in rpc                 -> raise GatewayTargetError
      ├─ isError or structuredContent.ok=false -> raise GatewayTargetError
      ├─ structuredContent | content[text] | result -> return dict
      └─ (failures inside gateway_operation emit "gateway.operation.throttled|error", status ok/throttled/error)
```

## Observability

Each operation creates a client span named `gateway.<protocol>.<operation>`,
injects the active W3C context, and emits:

- `agentic.gateway.requests` counter;
- `agentic.gateway.duration` histogram;
- `agentic.gateway.throttled` counter;
- `agentic.gateway.retry_after` histogram when the service supplies the header;
- a sanitized error or throttle event on failure.

Metric dimensions are limited to protocol, operation, and status. Target and
contract references remain span attributes; payloads and credentials are not
captured. AgentCore remains the distributed enforcement authority; the client
does not maintain local counters or implicitly replay side effects.

The independent tool-selection evidence hook receives `ToolSelectionEvidence`.
It carries the target reference, stage counts, authorization deny/error counts,
limit values, and the outcome. Tool names, tags, request content, credentials,
and identity values are deliberately absent. Hook failures are telemetry
fail-open and cannot widen or block the computed authorization result.

## Application integration

The existing `example_application.agentic.gateway` package is now a thin compatibility/application
adapter over this module. Deployment code uses the reusable target-definition
types directly. The application remains responsible for selecting targets,
loading settings, binding its identity service, and configuring telemetry
exporters.

## Certification boundary

Gateway certification follows the same ownership boundary as the runtime:
local probes exercise immutable target definitions, authorization ordering,
contract envelopes, signing, transport limits, and safe evidence through
injected fakes. The manifest declares only the public Contracts, Identity,
Policies, and Observability seams that Gateway consumes.

Provider-live certification is composed by the consumer with Deployment and
IAM. It proves one managed Gateway request and its policy/rate/trace evidence;
it does not make Gateway own target discovery, route selection, infrastructure,
or application assertions.
