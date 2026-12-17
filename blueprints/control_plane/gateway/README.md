# agentic-gateway

`agentic-gateway` is the reusable data-plane library for invoking Amazon Bedrock
AgentCore Gateway targets. It provides immutable, contract-backed target
definitions plus identity-aware, observable transports for MCP tools, AgentCore
Runtime targets, and inference connectors.

The package is domain-neutral. It contains no consumer configuration, target
catalog, credentials, registry implementation, deployment lifecycle, or AWS SDK
control-plane client.

Target (plan EXE-1, EXE-2, EXE-3, EXE-5): every model, tool and A2A call goes
through the shared Gateway in demo and prod (Gateway-only rule); MCP servers sit
at two levels, shared (hub) and spoke, both as Gateway targets; custom
interceptors are chained by AIGP. See [platform planes](../../../docs/platform-planes.html), [implementation plan](../../../docs/ROADMAP.md).

## What it does

- Invokes AgentCore Gateway MCP, API, Runtime, and inference targets through
  contract-backed definitions.
- Enforces identity-aware target/tool authorization, task-scoped exposure,
  bounded transport, credential policy, and TPM/RPM governance references.
- Preserves signed end-to-end trace context and emits payload-free Gateway
  evidence without selecting routes or discovering targets.
- Supplies a Context-source integration that binds exact read-only MCP tools,
  identity/authority metadata, application preflight, and native AgentCore
  policy without moving source selection or compilation into Gateway.

## Configuration ownership

`agentic_harness.control_plane.gateway.config` owns the reusable `BaseGatewayConfig` settings.
`agentic-config` supplies only shared configuration primitives; Consumer
subclasses and composes the Gateway settings in `src/example_application/configs/settings.py`.

## What it owns

| Area | Public API |
| --- | --- |
| Target definitions | `McpTargetDefinition`, `RuntimeTargetDefinition`, `ApiGatewayTargetDefinition`, `InferenceTargetDefinition` |
| Contracts | Protocol-to-`ContractKind` compatibility and `ContractEnvelope` validation |
| Outbound credentials | `TargetCredentialPolicy` with provider ARN references, OAuth scopes, or IAM/passthrough modes—never secret values |
| Invocation policy | Timeouts, request/response limits, replay semantics, streaming policy |
| Task-scoped tools | Immutable `ToolMetadata`/`ToolScopePolicy`, deterministic narrowing, per-tool authorization predicates, warning/hard exposure limits |
| Governance | Stable Cedar and native AgentCore rate-limit refs from `agentic-policies` |
| Identity seam | Native AgentCore identity/policy by default, optional shared application preflight, safe job-reference propagation, post-propagation SigV4 signing |
| Data plane | `list_tools_sigv4`, `call_tool_sigv4`, `invoke_runtime_via_gateway`, `converse_via_gateway` |
| Inference integration | Implements the transport edge for an already-selected `agentic_harness.shared.contracts.InferenceTarget`; it never selects or fails over models |
| Composition | `AgenticGatewayClient`, including identity-aware exact-name discovery for MCP calls |
| Observability | Client spans, safe error/throttle events, bounded request/duration/throttle metrics, W3C trace+baggage propagation |
| Test support | `StaticSigner`, `RecordingTransport`, `json_response` |

## Example

```python
from agentic_harness.control_plane.gateway import AgenticGatewayClient, McpTargetDefinition

client = AgenticGatewayClient(
    "https://example.gateway.bedrock-agentcore.us-east-1.amazonaws.com",
    "us-east-1",
    identity_service=identity_service,
    identity_provider=current_request_identity,
    instrumentation=instrumentation,
)

result = client.call_tool(
    "consumer-tools___get_status",
    {"application_id": "opaque-application-ref"},
    definition=McpTargetDefinition(
        name="consumer-tools",
        tool_names=("consumer-tools___get_status",),
    ),
    application_job_id="opaque-job-ref",
)
```

Every call applies the selected authorization mode before signing or network
access. `agentcore_native` is the reusable default: AgentCore IAM/JWT, managed
workload identity, Policy, target credentials, and native rate controls remain
the enforcement path without a custom Lambda interceptor. Applications that
need a domain preflight select `application_preflight_and_agentcore` and inject
`IdentityService`; Consumer does this for exact tenant, authority, and resource
checks. The native AgentCore controls still run afterward.

Trace, baggage, and safe identity-reference headers are added before SigV4
signing. Payloads, credentials, the AgentCore workload access token, and
high-cardinality identifiers are never recorded as metric dimensions.

Request/response interceptors are optional deployment extensions for reviewed
transformations, an external policy decision point, or buffered response
release. The client does not require or invoke them itself.

MCP interceptor passthrough explicitly preserves the original parsed request
body, or the response body and status. The empty-envelope passthrough convention
applies to HTTP targets. A custom financial interceptor using the public
`passthrough` helper supplies its original native event:
`passthrough("mcp", event=event)` for requests and
`passthrough("mcp", event=event, response=True)` for responses. Missing MCP
payloads raise instead of inventing a successful empty response. Composed
controls distinguish an unchanged explicit body from a rewrite, so a subsequent
denial or catalogue filter still applies.

## Module ownership

```text
agentic_harness.control_plane.gateway/
├── client.py                         # public composition facade
├── targets/
│   ├── common.py                     # common contract/invocation model
│   ├── credentials.py                # reference-only outbound auth
│   ├── mcp/                          # MCP definition, scoping, invocation
│   ├── runtime/                      # AgentCore Runtime definition/invocation
│   ├── api/                          # imported API target definition
│   └── inference/                    # inference definition/translation/invocation
├── integrations/
│   ├── agentcore_identity.py         # native mode + optional application preflight
│   └── agentcore_policy.py           # native Cedar/rate-policy references
├── transport/                        # wire format, SigV4, bounded HTTPS
└── observability/                    # Gateway-specific evidence/telemetry
```

The former flat modules remain import-compatible facades. New internal code
imports the owning module directly.

When a consumer owns a stable logical tool name but AgentCore Gateway advertises
an additional target namespace, use `call_discovered_tool`. It performs an
identity-aware `tools/list`, resolves exactly one compatible advertised name,
and then invokes that exact name. Missing and ambiguous matches fail closed;
authorization is still evaluated for both discovery and invocation.

Task-scoped discovery is opt-in and remains application-neutral:

```python
from agentic_harness.control_plane.gateway import McpTargetDefinition, ToolMetadata, ToolScopePolicy

target = McpTargetDefinition(
    name="operations",
    tool_names=("lookup", "update"),
    tool_metadata=(
        ToolMetadata(
            name="lookup",
            task_tags=("support",),
            capability_tags=("read",),
        ),
        ToolMetadata(
            name="update",
            task_tags=("support",),
            capability_tags=("write",),
        ),
    ),
    tool_scope=ToolScopePolicy(warning_limit=8, hard_limit=16),
)

visible = client.list_tools(
    definition=target,
    task_tags=("support",),
    capability_tags=("read",),
    tool_authorizer=lambda metadata: identity_service.may_use_tool(metadata.name),
    tool_selection_evidence_hook=selection_evidence.append,
)
```

Selection always narrows the tools returned by AgentCore. It intersects the
advertised candidates with the target declaration, requested task/capability
tags, and the injected authorization predicate. Predicate errors deny that
tool. A hard-limit breach rejects the complete selection. Evidence contains
only target references, counts, outcomes, and limit flags—never tool names,
tags, arguments, payloads, or identity values.

Existing targets are unchanged until `tool_scope`, task/capability tags, or a
tool authorizer is supplied. Existing MCP `tool_names` remain the declaration
boundary. API `tool_filters` remain native AgentCore deployment filters; the
selector consumes the already-filtered advertised operation names and does not
reinterpret or replace those filters.

Native 429s are surfaced as `GatewayThrottledError` with a bounded parsed
`Retry-After`. The library never automatically replays side-effecting calls.
AgentCore temporal-session `ConflictException` responses are surfaced
separately. A host with durable state may persist the replacement session and
retry an explicitly idempotent read once; side effects must resume through the
host's durable idempotency workflow.

## Target definitions and registry

A target definition is the versioned execution binding for one component
contract. Its `ref` can be published by `agentic-registry`, but the registry
continues to own discovery and lifecycle metadata only. It does not validate
protocols, authorize calls, sign requests, or execute targets.

API Gateway targets are represented for deployment and contract validation.
AgentCore exposes imported API operations as gateway tools, so consumers invoke
those operations through the same MCP `tools/list`/`tools/call` transport rather
than a second ad-hoc HTTP client.

## Host responsibilities

The host supplies endpoint/region configuration, an `IdentityService`, the
current `IdentityContext`, observability SDK/exporter setup, and deployment or
registry adapters. It resolves target governance refs into exact Cedar actions
and native target/agent/user TPM/RPM policies. For scoped tool discovery it also
supplies the per-tool authorization predicate and an optional evidence hook.
Credentials come from the normal AWS credential provider chain or an injected
signer; target definitions contain credential-provider references only, never
secret material.

The managed AgentCore MCP endpoint uses its advertised compatibility revision.
A generic standalone MCP client must perform `initialize` negotiation; this
AgentCore-specific transport is not a general-purpose MCP session client.

Every MCP discovery and tool response is checked against the exact generated
outbound request ID before it can succeed. The envelope requires JSON-RPC
`"2.0"`, a non-null request ID with matching type and value, and exactly one
object-shaped result or error. Error codes must be integers (not booleans);
messages must be strings. Malformed envelopes raise `GatewayProtocolError`;
valid remote RPC errors, `isError`, and typed `ok=false` tool outcomes raise
sanitized `GatewayTargetError`. All failures are classified inside the operation
span, without recording raw remote errors or replaying side effects.

JSON and bounded SSE bodies share this validation. SSE combines data lines
within each event, skips valid progress notifications, and requires exactly one
response envelope. A notification alone, unrelated request ID, or multiple
responses cannot complete the call. Standalone `parse_mcp_response` callers can
provide `expected_request_id`; all SDK network calls always provide it.
These local protocol checks follow [JSON-RPC 2.0](https://www.jsonrpc.org/specification)
and the [MCP message contract](https://modelcontextprotocol.io/specification/2025-06-18/basic/index);
they do not certify a provider-live target.

See [ARCHITECTURE.md](./ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](./BOUNDARIES.md), and
[BEST_PRACTICES.md](./BEST_PRACTICES.md).

## Certification

The data-only manifest at `certification/manifest.json` registers stable
`control_plane.gateway.*` adapters without adding the Testing capability to the
runtime package.

**Local evidence** proves target-definition validation, authorization before
network access, signed trace propagation, bounded transport, tool narrowing,
throttle handling, and the Gateway/Contracts/Identity/Policies/Observability
public seams with fakes only.

**Provider-live evidence** must come from the smallest deployed AgentCore
Gateway topology: an authenticated target invocation, managed policy/rate
decision, correlated payload-free trace, and cleanup-owned disposable target.
Local evidence cannot claim that AgentCore accepted a target, credential
provider, Cedar binding, or TPM/RPM configuration.
