# Best practices

## Define targets once

Create immutable target definitions near application composition or deployment,
reuse their contract/version references in registry records, and pass the same
definition to clients. Do not reconstruct target policy from discovery labels.

## Expose the smallest task-scoped tool set

Keep `tool_names` and native API `tool_filters` as the target's deployment-time
upper bound. Add content-free `ToolMetadata` only for declared operations, then
enable `ToolScopePolicy` where callers can provide trusted task/capability tags
and a per-tool authorization predicate.

- Derive task tags from trusted orchestration state, not raw prompt text.
- Treat capability tags as exact policy vocabulary, not descriptions.
- Fail closed when the authorization predicate errors.
- Use the warning limit to detect tool-catalog growth and the hard limit to
  reject unsafe exposure. Do not truncate.
- Keep limits small enough for predictable model/tool behavior.
- Emit selection evidence through the injected hook, without names or content.

Scoping supplements rather than replaces invocation authorization. A caller
must still authorize and contract-check the exact selected tool before network
execution.

## Keep authentication layers distinct

- Inbound Gateway IAM/JWT authentication identifies the caller.
- AgentCore Identity manages workload identity and outbound credentials.
- AgentCore Policy and native quotas enforce supported Gateway actions.
- `IdentityService` optionally preflights application action/resource policy.
- SigV4 authenticates the current workload to AgentCore.
- The Gateway execution role or configured provider authenticates downstream.
- The target repeats domain/job authorization where required.

Do not treat any one layer as a substitute for the others.

Use `agentcore_native` for reusable consumers whose authorization is fully
expressed through the managed AgentCore boundary. Select
`application_preflight_and_agentcore` when application-owned resource,
delegation, or tenant policy must run first. The second mode never replaces
AgentCore enforcement.

Keep custom request/response interceptors optional. Add one only for a concrete
requirement such as a reviewed transformation, external PDP integration, or
buffered response release; do not require a Lambda hop merely to duplicate
native AgentCore Identity and Policy.

## Use ambient or injected credentials

Prefer workload roles and the AWS credential provider chain. Inject a signer for
tests or specialized hosts. Store only credential-provider references in target
definitions; create OAuth/API-key providers through reviewed control-plane
deployment code and Secrets Manager. Declare OAuth scopes explicitly on the
target policy and keep passthrough modes separate from gateway-role IAM.

## Preserve end-to-end traces

Pass the existing `application_job_id` as the run correlation key and bind the
host's `Instrumentation`. The library injects active W3C trace context and
baggage before signing. Never add payloads, user IDs, application IDs, job IDs,
or target URLs as metric dimensions.

## Treat side effects conservatively

Set `side_effecting=True` for mutations and runtime invocations. Do not add
automatic retries unless the target contract declares idempotency and the caller
provides a stable idempotency key. Handle throttling separately from application
errors. Surface `GatewayThrottledError` and honor `Retry-After` only in an
idempotency-aware caller.

For native temporal sessions, classify a 409 as invalidation only when
AgentCore returns `ConflictException`. Persist the replacement session before
one safe idempotent replay; never replay a side-effecting target.

Attach stable Cedar/rate refs to target definitions and let deployment resolve
exact gateway target/action names after the targets exist. Path-based Runtime
targets require their own `<target>___POST:/invocations` Cedar actions; they are
not included in MCP tool discovery.
Inference targets likewise require exact path actions such as
`<target>___POST:/v1/chat/completions`; omit the Gateway-level `/inference`
routing prefix from the Cedar target action.

## Bound every request

Use the smallest practical timeout and request/response limits. Reject plaintext
endpoints. Parse only expected JSON or SSE envelopes and return sanitized errors
that omit downstream bodies.

For cross-Region AWS MCP targets, pin both the SigV4 service and signing Region;
the Gateway deployment Region is not necessarily the target's signing Region.
Use only AgentCore-supported outbound credential modes. Do not model anonymous
`NONE` credentials when the managed target API does not accept them.

## Test at the seam

Use `StaticSigner` and `RecordingTransport` to verify:

- authorization occurs before signing/network;
- missing `IdentityService` fails closed only for
  `application_preflight_and_agentcore`;
- `agentcore_native` reaches the managed boundary without a custom interceptor;
- the complete propagated header set is signed;
- no workload access token is emitted;
- contract mismatches fail closed;
- payloads do not enter telemetry;
- task/capability tags and per-tool authorization only narrow advertised tools;
- authorization predicate failures deny and hard-limit breaches reject before
  any selected set is returned;
- selection evidence contains counts and flags but no tool names or tags;
- side-effecting calls are not replayed.

Keep live AgentCore tests as a smaller deployment/E2E layer.

## Certification evidence

- Run local, architecture, and contract adapters before any AWS mutation.
- Keep local evidence deterministic and network-free; record only bounded
  target/contract references and result classifications.
- Use one cleanup-owned provider-live target to prove managed authentication,
  policy/rate enforcement, trace continuity, and protocol behavior.
- Never treat a mocked signer, local Cedar evaluator, or HTTP fake as evidence
  that AgentCore accepted the deployed configuration.

## Production agent operating patterns

- Authorize discovery and invocation separately: `tools/list` protects the
  bounded catalog read; `tools/call` protects the exact selected tool.
- Do not expose a broad catalog and rely on a model to ignore irrelevant tools.
  Deployment declarations form the ceiling, trusted task tags narrow it, and
  per-tool authorization narrows it again.
- A scoped result may only remove advertised tools. It must never synthesize,
  add, or substitute a tool.
- Record whether the request used deterministic dispatch, semantic selection,
  cache avoidance, or target invocation as bounded evidence without payloads.
