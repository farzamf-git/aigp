# Best practices

## Separate host lifecycle from workflow durability

- Use native AgentCore async tasks for bounded work and complete them in
  `finally`.
- Keep Temporal/Durable responsible for retries, workflow history, waits,
  replay, cancellation, and compensation.
- Never treat a native task ID as a durable workflow checkpoint.

## Keep execution hosts modular

- Route and authorize before selecting a host adapter.
- Keep Gateway on the production path for identity, policy, contracts, and
  throttling regardless of AgentCore, Lambda, or EKS/ECS hosting.

## Select the protocol before packaging

- Use HTTP for request/response agents and existing web frameworks.
- Use MCP for tool-centric runtimes.
- Use A2A for direct agent-to-agent protocol participation.
- Use AG-UI for frontend event streaming.

The protocol determines the runtime container contract and must match the
deployed server.

Configure Runtime V1/V2 and microVM/Instances explicitly. Treat platform and
compute as independent provider dimensions: validate V2 against the current
AWS Region list, and separately require a reviewed application Region
allowlist and exact capacity-provider ARN for Runtime Instances. Never let a
starter-toolkit path silently discard `platformVersion` or capacity-provider
intent; fail locally and use the native control-plane adapter.
When a capacity provider is selected, omit `networkConfiguration` from both
CreateAgentRuntime and UpdateAgentRuntime requests. Validate both request
shapes against the installed botocore model so future SDK changes fail locally.

## Contribute the image contract; let CI build it

Publish Runtime packaging intent through `AGENTCORE_RUNTIME_IMAGE` rather than
duplicating Dockerfile metadata in each application. Keep the Dockerfile path
repository-relative, declare the target platform, and retain the mandatory
`GIT_SHA`, `IMAGE_TAG`, and `BUILD_REF` arguments so CI can bind the image to
source and one build execution.

The application selects this requirement alongside other AIGP and
application image contributions. `agentic-ci` validates the aggregate and owns
build, scan, SBOM, signing, publication, and immutable evidence. Runtime must
not call those tools or services, and Deployment must consume the digest
produced by CI rather than rebuilding or retagging the image.

## Preserve trace continuity

Inject the observability module's current carrier through
`propagation_injector`. The invoker forwards `X-Amzn-Trace-Id`, `traceparent`,
`tracestate`, and `baggage`; explicit invocation values take precedence.
Treat baggage as bounded correlation metadata, never as trusted authority.
Use `agentic.journey_id` as the canonical cross-capability journey key. Legacy
aliases may be emitted during migration, but conflicting aliases must collapse
to the canonical value rather than creating split traces.
For managed AgentCore runtimes, inherit the Runtime OTEL environment rather
than recreating it in each application: it enables observability, selects the
unified trace destination, supplies the service name, and configures W3C/X-Ray
propagation. The execution role must also allow `logs:PutResourcePolicy` and the
documented X-Ray write/sampling actions. Verify current-runtime exports in the
runtime log group's `otel-rt-spans` stream, while accepting `aws/spans` for
older runtime/ADOT combinations; correlated runtime logs alone prove
instrumentation but not backend delivery.

## Make session identity explicit

Provide a stable AgentCore session ID of at least 33 characters and a separate
runtime user ID when needed. Do not encode authorization decisions into the
session ID or reconstruct domain records from it.

## Reuse clients and bound calls

Construct one invoker per region/configuration or inject a long-lived client.
Set conservative connection and read timeouts and the smallest practical
response byte limit. The default client performs no automatic SDK retry because
runtime calls may have side effects.

## Keep production runtimes private and authenticated

Prefer `NetworkMode.VPC`, least-privilege execution roles, and a reviewed JWT
authorizer. Use the request-header allowlist only for non-secret context headers.
Do not forward `Authorization`, cookies, or proxy credentials into application
code.

## Compose operational controls explicitly

Install health, diagnostics, or operator controls through named
`RuntimeControl` objects. Match only a versioned reserved envelope, handle the
request before business dispatch, and emit bounded control lifecycle evidence.
Do not make Runtime import a governance capability merely because the application
selects both. A matcher error must fail closed and must not expose the payload
or classifier exception.

## Keep secrets out of specifications

`EnvironmentConfiguration` is for flags, service names, endpoints, and other
non-sensitive settings. Resolve database passwords, API keys, OAuth secrets,
and exporter headers from Secrets Manager or another identity-owned provider at
runtime. `exporter_headers_secret_ref` is an opaque reference and is not emitted
as an environment variable.

Treat the provider's 50-variable launch bound as a local build-time invariant.
Keep boot-critical runtime identity and observability settings explicit. When
deployment-discovered non-secret references exceed the remaining budget, use
the Config capability runtime-reference bundle rather than weakening controls or
silently omitting wiring. Runtime validates the final count; Config validates,
content-binds, and restores the bundle.

## Compose memory deliberately

Use `NO_MEMORY` for stateless tools, `STM_ONLY` for bounded multi-turn sessions,
and `STM_AND_LTM` only when the memory package defines retention, namespace,
consent, curation, and deletion behavior. The runtime mode is not a substitute
for those policies.

## Test at seams

Use the included fakes to verify:

- context headers are normalized case-insensitively;
- trace and baggage survive a hop;
- identity restoration is called without becoming authorization;
- configured controls bypass business work while unconfigured payloads remain
  ordinary application input;
- request dictionaries match the installed botocore service model;
- response streams close on success and oversize failure;
- access, throttle, validation, not-found, and service errors are typed;
- importing or constructing models does not create AWS clients.

## Production agent operating patterns

- Carry a versioned `AgentInvocation` across A2A boundaries instead of a
  framework object or full conversation. Validate target, contract,
  correlation, context budgets, and payload schema on receipt.
- Return one discriminated typed outcome; keep raw exceptions only in protected
  local telemetry.
- Preserve the owner and ordered `required_build_arguments` from
  `AGENTCORE_RUNTIME_IMAGE` through adopter aggregation, executable CI build
  specs, Docker arguments, and immutable image evidence. Missing argument
  values must block the build.
- Bound serialized A2A input independently from Runtime response limits. Reject
  oversized inherited context before network dispatch.
- A direct local compatibility adapter may preserve the host API, but remote
  production paths must exercise the same typed contract used in deployment.
