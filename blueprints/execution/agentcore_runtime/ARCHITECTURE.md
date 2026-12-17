# AgentCore Runtime Integration architecture

## Configuration ownership

Only AgentCore host and direct-invocation settings are owned by
`agentic_harness.execution.runtime.agentcore.configuration` (`BaseAgentCoreRuntimeConfig`).
Consumer composes them with Orchestration topology/mode, Durable backend,
Registry discovery, and application Storage settings in `src/example_application/configs/settings.py`.

```mermaid
flowchart LR
    App[Application handlers] --> Host[AgentCoreRuntimeHost]
    AgentCoreSDK[BedrockAgentCoreApp] --> Host
    Controls[Injected Runtime controls] --> Host
    Health[Health capability] -. optional adapter .-> Controls
    Host --> Context[RuntimeRequestContext]
    Context -. opaque callback .-> Identity[Identity module]
    Host --> App

    Caller[Application caller] --> Invoker[AgentCoreRuntimeInvoker]
    Observability[Observability capability] --> Context
    Observability --> Invoker
    Invoker --> DataPlane[bedrock-agentcore data plane]

    Deployment[Deployment module] --> Spec[RuntimeSpec]
    Spec -. pure AWS dictionaries .-> Deployment
    Memory[Memory module] -. opaque ref and mode .-> Spec
```

## Ownership modules

```text
agentic_harness.execution.runtime.agentcore/
├── context/         AgentCore adaptation over Observability propagation
├── hosting/         AgentCore app lifecycle and ordered control dispatch
├── invocation/      direct data-plane client and stream ownership
├── specification/   pure AgentCore deployment and image intent
├── configuration/   reusable consumer setting bases
├── integrations/    optional cross-Harness adapters
├── providers/       AgentCore, Lambda, HTTPS-container and local dispatch
└── testing/         deterministic fakes
```

Shared **Contracts** contain immutable references, sessions, invocations,
responses, protocol values, trace context, and dependency-inversion seams.
1. **Context** normalizes the AgentCore SDK context without importing it,
   preserves AWS X-Ray plus W3C trace fields, and resolves
   `agentic.journey_id` before migration aliases.
2. **Hosting** lazily creates `BedrockAgentCoreApp`, adapts sync/async handlers,
   dispatches explicitly configured controls before business work, and exposes
   lifecycle hooks.
3. **Invocation** lazily creates or accepts a reusable boto3 client, emits
   exact `InvokeAgentRuntime` fields, bounds the response, and closes its
   stream.
4. **Specification** describes deployable runtime behavior without creating or
   updating infrastructure. The OTEL specification emits the canonical
   AgentCore observability environment, including unified trace delivery to
   the runtime's `otel-rt-spans` CloudWatch stream for current runtimes, with
   `aws/spans` retained as an older-runtime compatibility destination. It also
   contributes `AGENTCORE_RUNTIME_IMAGE` as a portable
   `DeployableImageRequirement`; it does not execute the build.
5. **Configuration** owns only portable AgentCore host/invocation settings.
6. **Providers** adapt an already-selected shared host contract to AgentCore,
   Lambda, HTTPS containers, or local handlers. They do not discover, score,
   authorize, or reroute.
7. **Integrations** adapt optional Health or future AIGP capabilities to
   Runtime-owned protocols without changing core package dependencies.
8. **Testing** supplies deterministic fakes with no SDK, credentials, network,
   telemetry, or event-loop installation.

## Execution hosts and native async

```text
Registry describes -> Routing selects -> Gateway governs -> RuntimeHostTarget
                                                        ├─ agentcore
                                                        ├─ lambda
                                                        ├─ http_container
                                                        └─ local
```

`RuntimeHostDispatcher` invokes an authority hook before dispatch and emits
content-free evidence. It never discovers or reroutes a target.

`NativeAsyncTaskManager` wraps AgentCore task registration/completion. It keeps
lifecycle probes busy but creates no durable checkpoint, timer, retry,
compensation, or replay record. Temporal remains Consumer's outer authority.

The host target contract is owned by shared Contracts. Provider binding is
owned here. Concrete Consumer agent names and selected provider bindings remain
in `src/example_application/configs/config.yaml`; Consumer business dispatch remains in
`src/example_application/agentic/runtime/`.

## The call stack

`AgentCoreRuntimeHost.handle` is the primary dispatch: it normalizes context,
checks ordered injected controls, then invokes the business handler.

```text
AgentCoreRuntimeHost.handle(payload, context)   # async
├─ request_context = normalize_request_context(context, identity_resolver=self._identity_resolver)
│     ├─ read headers/session_id/request_id from Mapping or object
│     ├─ identity = identity_resolver(carrier, context)  # opaque; package never authenticates
│     ├─ identity_evidence = identity_evidence_resolver(...)  # optional safe projection
│     ├─ journey = journey_resolver(...)                      # optional Observability object
│     └─ trace = trace_context_from_headers(carrier)
├─ for control in self._controls
│     ├─ control.matches(payload) failure -> sanitized RuntimeHostError
│     └─ [matched] -> control.handle(payload, request_context) # terminal
├─ invocation = RuntimeInvocation(payload, protocol=self._protocol, trace=request_context.trace)
└─ return await _maybe_await(self._handler(invocation, request_context))   # terminal, injected RuntimeHandler

handle_sync(payload, context)
├─ [event loop running] -> raise RuntimeHostError("cannot run inside an active event loop")
└─ else asyncio.run(self.handle(...))

build_app()   # lazy, memoized
├─ factory = self._app_factory or (from bedrock_agentcore import BedrockAgentCoreApp)   # ImportError -> RuntimeHostError
├─ try: app = factory(debug=..., lifespan=...)           # wires injected startup/shutdown hooks
│  └─ except TypeError: app = factory()                  # compatibility fallback without lifespan
└─ @app.entrypoint async entrypoint(payload, context): return await self.handle(...)
```

## Optional dependencies

Importing `agentic_harness.execution.runtime.agentcore` requires neither boto3 nor the AgentCore SDK. boto3
is imported only when an uninjected invoker first needs a client.
`bedrock_agentcore` is imported only when `build_app()` is called without an
injected app factory. `agentic-health` is imported only when the optional
`health_control` adapter is configured and classifies a request.

`RuntimeSpec.platform_version` serializes the native AgentCore
`platformVersion`; capacity-provider configuration identifies Runtime
Instances. These choices are provider-accurate but independent: a capacity
provider may be selected with V1 or V2, subject to the separate Region
allowlists. The starter-toolkit adapter rejects V2/Instances instead of
silently deploying V1 microVM. Consumer validates each selected feature before
provider access and carries platform/compute/capacity metadata into its local
Health contract, while control-plane Health evidence remains the verified
source.

For Runtime Instances, the native create/update payload contains
`capacityProviderConfiguration` and deliberately omits
`networkConfiguration`. VPC/network intent belongs to the capacity provider;
microVM Runtime payloads continue to serialize `networkConfiguration`.

## Consumer composition

```text
AgentCore RequestContext
  -> AgentCoreRuntimeHost
     -> Consumer identity resolver
     -> Consumer privacy-safe identity evidence projector
     -> Consumer JourneyContext resolver
     -> Consumer Observability event emitter
     -> optional Health RuntimeControl
     -> consumer business handler
```

`example_application.agentic.runtime.platform.consumer_runtime_host_bindings` is the consumer-owned
composition root shared by the supervisor and specialist Runtime entrypoints.
It does not add a network interceptor. AgentCore remains the host and identity
transport; the adapter only binds already-selected AIGP capabilities to
Runtime protocols.

## Delivery composition

```text
agentic-agentcore-runtime
  └─ AGENTCORE_RUNTIME_IMAGE: DeployableImageRequirement
                         |
                         v
consumer selects + aggregates reusable/application image requirements
                         |
                         v
agentic-ci validates Dockerfile/build arguments and builds/publishes
```

The requirement carries capability ownership, repository-relative Dockerfile,
target platform, and mandatory provenance build arguments. Runtime owns that
declaration because it owns the container contract. The adopter owns which
capabilities are packaged together. CI owns build, scan, signing, publication,
and release evidence. CI preserves the declared owner and ordered required
arguments rather than reducing all contributions to one hard-coded build
shape. Deployment consumes the resulting immutable image reference.

## Data-plane flow

1. The caller supplies a known `RuntimeRef`; no discovery occurs.
2. Explicit trace fields are merged with missing fields from an injected
   propagation carrier. The canonical journey is emitted as
   `agentic.journey_id`, with bounded migration aliases.
3. The invocation is serialized to exact AgentCore SDK parameter names.
4. The boto3 client performs one invocation with SDK retries disabled by
   default.
5. The response body is read to a configured maximum and closed in all cases.
6. AWS and HTTP failures become sanitized typed exceptions.
