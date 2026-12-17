# AgentCore Runtime Integration

`agentic-agentcore-runtime` is the provider integration for hosting and directly
invoking Amazon Bedrock AgentCore runtimes. It adapts shared execution contracts
and Observability propagation to AgentCore, provides a lazy
`BedrockAgentCoreApp` wrapper, a bounded boto3 data-plane invoker, composable
reserved controls, pure AgentCore specifications, and deterministic test doubles.

The package does not discover runtimes, create AWS resources, route through
AgentCore Gateway, authenticate identities, install an OpenTelemetry SDK, or
retry workflows.

Target (plan EXE-1, EXE-2, X-7): AgentCore Runtime hosts the agents, MCP servers and A2A callees; MCP and A2A calls go through the Gateway. The unreleased AgentCore Runtime CDK construct is deleted (X-7). See [the planes page](../../../docs/platform-planes.html) and [the implementation plan](../../../docs/ROADMAP.md).

## What it does

- Hosts agents in Amazon Bedrock AgentCore Runtime through a reusable application
  wrapper, lifecycle contract, and injected control requests.
- Invokes Runtime endpoints with bounded payloads, typed responses/errors, and
  W3C trace/baggage propagation.
- Defines AgentCore network, JWT, memory, filesystem, lifecycle, and OTEL
  specifications plus deterministic test doubles.
- Tracks bounded native AgentCore asynchronous tasks for Runtime liveness
  without claiming workflow durability.
- Dispatches already-selected AgentCore, Lambda, HTTPS-container, or local
  targets through injected adapters without performing business routing.
- Reuses provider-neutral execution contracts from Contracts and trusted
  W3C/baggage mechanics from Observability.
- Integrates optionally with Health and Identity through narrow application
  composition seams.
- Contributes `AGENTCORE_RUNTIME_IMAGE`, a portable
  `DeployableImageRequirement` describing the Runtime-owned image input. The
  consuming application aggregates it; CI validates, builds, scans, signs, and
  publishes it.

## Ownership structure

| Owner | Responsibility |
| --- | --- |
| `agentic_harness.shared.contracts.execution` | Shared invocation, response, session, trace, context, and host/client ports |
| `context/` | AgentCore request adaptation over Observability propagation |
| `hosting/` | AgentCore application lifecycle and pre-business control dispatch |
| `invocation/` | Direct data-plane invocation, stream ownership, and typed failures |
| `specification/` | Pure network, JWT, lifecycle, filesystem, OTEL, memory, and deployable-image intent |
| `configuration/` | AgentCore host/invocation setting base |
| `integrations/` | Optional adapters to independently installable capabilities |
| `providers/` | Dispatch adapters for an already-selected AgentCore, Lambda, HTTPS-container, or local host |
| `testing/` | Deterministic fakes and recording invokers |

`agentic_harness.execution.runtime` is a provider namespace and exports no
runtime implementation. Consumers select
`agentic_harness.execution.runtime.agentcore` explicitly; former flat provider
re-exports were removed in `0.2.0`.

## Configuration ownership

`agentic_harness.execution.runtime.agentcore.configuration` owns only
`BaseAgentCoreRuntimeConfig`. Consumer composes it with independently owned
Orchestration, Durable, Registry, and application Storage settings in
`src/example_application/configs/settings.py`.

The base also carries the explicit Runtime platform/compute contract:
`platform_version`, `compute_type`, optional `capacity_provider_arn`, the
reviewed Runtime V2 Region list, and the application-supplied Runtime Instances
Region list. Runtime V2 and Runtime Instances are independent provider
dimensions: Instances fail closed unless a capacity provider and verified
Instances Region are present, but do not require V2. Launch environments expose
these non-secret values to Health; the control-plane adapter separately
verifies the deployed values.

## Public surface

| Area | Main API |
| --- | --- |
| Protocol and values | `RuntimeProtocol`, `RuntimeRef`, `RuntimeSession`, `RuntimeInvocation`, `RuntimeResponse` |
| Context | `RuntimeRequestContext`, `TraceContext`, `normalize_request_context`, baggage helpers |
| Host | `AgentCoreRuntimeHost` |
| Reserved controls | `RuntimeControl`; optional public `health_control` adapter |
| Direct data plane | `AgentCoreRuntimeInvoker` |
| Host dispatch | `RuntimeHostTarget`, `RuntimeHostDispatcher`, provider-specific host adapters |
| Native async lifecycle | `NativeAsyncTaskManager`, `NativeAsyncTaskRef` |
| Pure configuration | `RuntimeSpec` and its network, JWT, lifecycle, filesystem, OTEL, environment, and memory binding models |
| Delivery contribution | `AGENTCORE_RUNTIME_IMAGE` (`DeployableImageRequirement`) |
| Tests | `RecordingRuntimeInvoker`, `FakeStreamingBody`, `FakeAgentCoreDataClient`, `FakeAgentCoreApp` |

## Host example

```python
from agentic_harness.execution.runtime.agentcore import AgentCoreRuntimeHost


async def handle(invocation, context):
    return {
        "session_id": context.session_id,
        "result": await run_agent(invocation.payload),
    }


app = AgentCoreRuntimeHost(
    handle,
    identity_resolver=restore_identity_references,
    controls=(application_control,),
).build_app()
```

Both the AgentCore SDK and identity resolver are optional at package import
time. The resolver returns an opaque identity object; authorization remains
owned by the identity/application layer.

Health is also optional. A consumer that selects both capabilities composes them
explicitly:

```python
from agentic_harness.execution.runtime.agentcore import AgentCoreRuntimeHost
from agentic_harness.execution.runtime.agentcore import health_control

host = AgentCoreRuntimeHost(
    handle,
    controls=(health_control(runtime_health_responder),),
)
```

Controls are checked before the business handler and emit only bounded
lifecycle evidence. They do not install a new network hop or replace
AgentCore-native health, identity, or authorization.

AWS-facing entry points accept either a region string or
`agentic_harness.shared.config.AwsEnvironment`, preserving custom endpoint routing without
making runtime own application settings or credential resolution.

## Direct invocation

```python
from agentic_harness.execution.runtime.agentcore import (
    AgentCoreRuntimeInvoker,
    RuntimeInvocation,
    RuntimeRef,
    RuntimeSession,
)

invoker = AgentCoreRuntimeInvoker(
    region_name="us-east-1",
    propagation_injector=inject_current_otel_headers,
)
response = invoker.invoke(
    RuntimeInvocation(
        runtime=RuntimeRef(
            identifier="arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/example",
            qualifier="prod",
        ),
        session=RuntimeSession(session_id="session-" + "0" * 40),
        payload={"message": "hello"},
    )
)
```

The invoker performs exactly one application call, consumes and closes the
streaming response, and emits sanitized typed failures. Registry discovery,
gateway-mediated calls, and policy-aware retries remain outside this package.
For journey continuity it emits the canonical `agentic.journey_id` baggage key
plus temporary `journey_id` and `application_job_id` aliases.

## Consumer adoption

Consumer keeps business dispatch in `src/example_application/agentic/runtime/` and composes the generic
host in `example_application.agentic.runtime.platform.consumer_runtime_host_bindings`. That adapter:

- restores safe AgentCore Identity references for the selected agent/workload;
- projects privacy-safe identity evidence into Runtime lifecycle telemetry;
- resolves the canonical Observability journey and Runtime session;
- sends request/control lifecycle events through Consumer instrumentation; and
- installs Health as an optional Runtime control with heartbeat startup/shutdown.

The single-runtime and per-agent entrypoints share this composition. Consumer
still owns PDF/application handling, domain contracts, orchestration, and
business outcomes.

Consumer also declares its selected runtime hosts in
`agentcore_runtime.hosts`. The current production bindings select AgentCore for
all five agents. A consumer may instead bind a Lambda, HTTPS ECS/EKS service,
or local handler without changing shared execution contracts. Registry still
describes candidates, Routing selects them, Identity/Policies authorize them,
Gateway remains the governed remote boundary, and Runtime only dispatches the
already-selected host.

Consumer includes `AGENTCORE_RUNTIME_IMAGE` in its adopter-owned image
aggregation rather than duplicating the Runtime Dockerfile, platform, or
required provenance build arguments. Runtime owns the requirement; CI owns the
build/publish lifecycle; Consumer owns selection and product composition. The
CI adapter must retain the Runtime owner and ordered required arguments in both
the executable build spec and image evidence.

## Runtime specification

Lifecycle limits follow compute type, independently of platform V1/V2.
`LifecycleConfiguration` permits 60–1,209,600 seconds and requires idle timeout
≤ maximum lifetime. `RuntimeSpec` narrows both attributes to 28,800 seconds
when no capacity provider selects Instances. The native create/update and
starter-toolkit serializers repeat this check, including values introduced by
Pydantic's unvalidated `model_copy(update=...)` seam.

Instances may use the fourteen-day range, but the runtime's maximum lifetime
must also fit the exact selected capacity provider's maximum. That fresh
provider read belongs to Delivery's `AgentCoreRuntimeCapacityPreflight`, composed
through `DeploymentEngine` mutation checkpoints. Runtime specification
construction does not contact AWS. Local boundary and installed-SDK shape
tests are controlled evidence, not provider-live certification.

`maxLifetime` bounds a compute instance. AWS documents that a logical session
can continue on another instance; this does not supply application durable
workflow replay, compensations, or recoverable human approvals. Applications
select their orchestration and durable-state adapters separately.
See the provider's [lifecycle constraints](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-lifecycle-settings.html)
and [Delivery composition](../../delivery/deployment/README.md).

`RuntimeSpec.to_agentcore_configuration(operation="create" | "update")` emits
the nested configuration keys accepted by the selected operation, including
their installed-SDK differences, while excluding deployment inputs such as the
runtime name, artifact, execution role, tags, and client token.
When `capacityProviderConfiguration` selects Runtime Instances, serialization
omits `networkConfiguration` for both create and update because the native
control-plane operations do not accept both fields together.
`to_starter_toolkit_configuration()` emits the matching subset accepted by
starter-toolkit `Runtime.configure`. `runtime_environment_variables()` exposes
the non-secret launch environment inherited by consumers. When OTEL is enabled,
that includes AgentCore observability activation, unified CloudWatch trace
delivery, service identity, and W3C/X-Ray propagators. Current AgentCore
runtimes write an `otel-rt-spans` stream in their runtime log group; older
runtime/ADOT combinations may use the account-level `aws/spans` group.

AgentCore accepts at most 50 launch environment variables. Runtime enforces
that provider bound; Config owns the portable, content-bound reference bundle
used when an application has more generated infrastructure references. Consumer
adopts that composition with one bundle plus explicit agent selection, release
revision, platform, and OTEL variables. Runtime does not interpret those
application references or absorb Config ownership.

Memory is represented as an opaque `MemoryBinding`. It can select AgentCore's
`NO_MEMORY`, `STM_ONLY`, or `STM_AND_LTM` integration mode without importing or
reimplementing a memory package.

See [ARCHITECTURE.md](./ARCHITECTURE.md),
[BEST_PRACTICES.md](./BEST_PRACTICES.md),
[BOUNDARIES.md](./BOUNDARIES.md), and
[DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md). Local and provider-live proof
boundaries are documented in [CERTIFICATION.md](./CERTIFICATION.md).
