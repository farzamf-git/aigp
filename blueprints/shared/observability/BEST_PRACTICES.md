# Best Practices

## Certification

- Use the in-memory recorder and structural fixtures for deterministic local
  probes; do not require an exporter or cloud backend.
- Let Observability's contract probe own its evidence-contract and Config
  integration edges.
- Keep certification evidence content-free and bounded, just like production
  telemetry.
- Never import `agentic_harness_testing` from Observability runtime modules.

## Instrument boundaries, not every function

Create spans for agent turns, model invocations, tool calls, workflow steps,
remote calls, and queue produce/consume operations. Avoid spans for trivial
helpers; excessive spans add cost and obscure the execution path.

## Keep content off by default

Do not attach prompts, model inputs/outputs, tool arguments/results, documents,
credentials, or authorization data as ordinary attributes. If diagnostics
require content, choose metadata first. Use `redacted` only with a reviewed
redactor and a retention/access policy.

## Treat metrics as aggregates

Declare a small set of low-cardinality dimensions such as operation,
environment, outcome, model family, or tool class. Never use request, run,
session, user, tenant, customer, trace, or span IDs as dimensions. Put those
identifiers on spans/logs through `CorrelationContext`.

## Preserve semantic conventions

Use `OperationDefinition` fields for current `gen_ai.*` and `server.*`
attributes and add standard OpenTelemetry semantic keys where a stable
convention exists.
Keep product-specific values under a product namespace rather than redefining a
standard key.

## Model long-running work as linked traces

Use one random opaque `JourneyContext` for the application objective. Create a
new trace after a queue, durable checkpoint, retry, or human-review pause, and
link it to the predecessor with `SpanContextReference`/`SpanLink`. Do not keep a
span open across an unbounded wait and do not forge a parent-child relationship.

Persist only `JourneyContinuation`. It contains no token, claim, credential,
principal, or authority. Revalidate identity and authority before resumed work.

## Certify evidence explicitly

Build application/profile requirements from `EvidenceRequirement`; evaluate
them with `evaluate_completeness`. Include final response-release authorization
where an output crosses a trust boundary. Completeness is a coverage signal,
not proof that an authorization decision was correct.

For live telemetry, normalize provider records into
`TelemetrySpanObservation` and compare them with a
`TelemetryAccuracyProfile`. Use a durable application-owned record as the
oracle for the opaque journey, tenant, principal, job, and authority references.
Check component-specific agent/workload stability separately because those
identities legitimately change at delegation boundaries. Validate duration
arithmetic and error status; do not infer correctness merely from the presence
of spans or a latency aggregate. A journey may cross multiple linked traces, so
require one exact journey key across boundaries rather than forging a
parent-child relationship across queues, durable resumes, or human waits.
Cloud backends may deliver spans after the business response: poll a bounded
window by the exact opaque journey key, and preserve the latest partial
observation set on timeout. Never replace partial evidence with an empty result,
because that hides whether the real defect is a missing component, identity
field, error span, or delivery delay.

Certify exporter transport independently with `TelemetryDeliveryProfile`.
Normalize only content-free outcomes: the inspected producer, signal, provider,
bounded window, status, affected-item count, and a reviewed reason code. A
`clear` observation means the complete window was successfully queried and no
terminal exporter rejection was found; it does not prove that every item was
delivered. Require both delivery-health and normalized telemetry completeness
for a live certification claim. Never persist raw collector messages, payloads,
stack traces, credentials, or endpoint addresses in portable evidence.

## Configure telemetry once

Install/configure the OpenTelemetry SDK, resource, sampling, processors,
exporters, and propagators in the application composition root. Do not configure
providers in reusable libraries or business modules.

Import the OpenTelemetry implementation explicitly in new composition code:

```python
from agentic_harness.shared.observability.integrations.opentelemetry import instrumentation
```

Use `agentic_harness.shared.observability.instrumentation` for provider-neutral contracts and
test seams. Package-root and former flat imports are compatibility surfaces.

## Flush freeze-prone runtimes explicitly

Lambda Web Adapter and similar hosts can freeze the process immediately after a
response. For critical asynchronous boundaries, call
`integrations.opentelemetry.flush_traces()` before returning. Configure the
application-to-collector OTLP timeout to exceed the collector's bounded retry
window. Do not rely on an in-memory collector sending queue after the runtime
can freeze; make the critical export synchronous and bounded instead.

Treat a required flush failure as a retryable delivery failure only when the
business operation is idempotent. Preserve the original business exception if
both business processing and best-effort telemetry flushing fail.

## Extend owner-local configuration

Application configuration should inherit or compose
`agentic_harness.shared.observability.config.BaseObservabilityConfig`. Do not add new
Observability fields to a universal Config feature registry. Keep account,
Region, ARN, KMS, credential, and deployment values application-owned.

## Sanitize every propagation boundary

Use `PropagationBoundary.EXTERNAL` for caller traffic. External baggage is
discarded by default; authenticate and create identity/journey evidence from
trusted server-side state. Use `TRUSTED_INTERNAL` only for controlled
service-to-service paths and still pass the bounded allowlist. Never treat
trace, baggage, journey, session, principal, or authority references as
authorization evidence.

Do not forward arbitrary ambient OpenTelemetry baggage. Use
`inject_trusted_context_headers`, which strips identity/security fields and
`X-Amzn-Trace-Id`.

## Separate the four sampling decisions

Configure SDK head recording, recorded-span ingestion, trace-summary indexing,
and durable audit independently. Transaction Search can only retain spans that
were recorded. A sampled profile must not claim complete end-to-end evidence;
durable authorization/audit evidence remains complete regardless of trace
sampling.

## Treat query definitions as reviewed code

Use versioned catalog queries and typed parameters. Keep high-cardinality
references in logs/traces rather than metrics, configure source log-group field
indexes for equality lookups, and join selected AWS API calls to CloudTrail
with a bounded time window plus request ID.

## Keep AWS specifications declarative

Resolve account, Region, KMS, access-role, log-group, and service settings in
the consuming deployment. Do not add AWS clients, credentials, provisioning, or
application-specific defaults to this package.

Import these specifications through
`agentic_harness.shared.observability.integrations.aws`. The legacy
`agentic_harness.shared.observability.aws` path remains a compatibility facade.

## Verify all three signals

Tests should assert normalized records with `InMemoryTelemetryRecorder`.
Deployment checks should separately verify that traces, correlated logs, and
bounded metrics reach the configured backend.

## Preserve one immutable evidence epoch

Collect the correlated journey once per certification attempt and let every
downstream probe read that immutable snapshot. Do not let independently polled
families certify different trace-ingestion windows. Persist the run-level
breakdown to an encrypted, point-in-time-recoverable application-owned store;
production certification must fail when required persistence is unavailable.
Keep previous attempts immutable for diagnosis instead of overwriting them
during a retry.

## Production agent operating patterns

- Record decision shape as well as work: deterministic versus semantic routing,
  fan-out width, fan-in policy, agent/model hops, exposed/loaded/invoked tool
  counts, and termination reason.
- Project content-free architecture evidence into evaluation: context byte/token
  growth, duplication ratio, sequential critical-path ratio, and unnecessary
  classifier use for known intents.
- For parallel work, give siblings one journey but distinct invocation/span
  identities, then link every completed or failed branch at fan-in.
- For A2A calls, retain source, target, contract, authority, and outcome
  references without recording the handoff payload.
