# Agentic Observability

`agentic-observability` is the reusable observability capability for agents,
workflows, model calls, tools, APIs, and messaging. Its ownership-first modules
separate provider-neutral instrumentation, execution context, evidence, and
configuration from explicit OpenTelemetry and AWS integrations. The host
application owns SDK/provider setup, resources, processors, exporters,
collectors, credentials, provisioning, and backends.

## What it does

- Instruments journeys, agents, models, tools, APIs, workflows, and handoffs
  with privacy-safe spans, events, logs, and metrics.
- Preserves end-to-end and identity-aware correlation across retries, durable
  resumes, queues, and human review.
- Deterministically checks normalized span timing, component coverage, journey
  continuity, and opaque identity propagation against a host-supplied oracle.
- Defines provider-neutral telemetry, query, sampling, and AWS destination
  specifications while the host owns exporter setup.
- Provides an explicit, host-invoked trace flush hook for short-lived or
  freeze-prone runtimes without taking ownership of their providers/exporters.
- Defines the durable run-evidence contract used by hosts to persist one
  content-free trace snapshot per correlated run. Consumer provisions the
  backing table declaratively and binds certification matrices to immutable
  journey-evidence attempts.

## Certification

[`certification/manifest.json`](certification/manifest.json) registers
deterministic local, architecture, and shared-contract probes with the reusable
Testing capability. Observability owns the consumer-side proofs for generic
evidence contracts and owner-local Config models. Registration does not install
an OpenTelemetry SDK, export telemetry, query AWS, or capture application
content.

## Ownership-first package layout

```text
agentic_harness.shared.observability/
├── instrumentation/
│   ├── models.py          # operations, events, metrics and normalized records
│   ├── policies.py        # redaction, enrichment and dimension ports/defaults
│   ├── api.py             # stable Instrumentation SDK surface
│   └── testing.py         # deterministic in-memory recorder
├── context/
│   ├── journey.py         # one objective across multiple traces
│   ├── correlation.py     # task-local and trace/log correlation
│   ├── identity.py        # opaque, privacy-safe identity evidence
│   ├── propagation.py     # trusted propagation surface
│   └── continuation.py    # durable continuation and portable links
├── evidence/
│   ├── models.py          # evidence value objects
│   ├── catalog.py         # canonical event catalog
│   ├── records.py         # projections, builders and scopes
│   ├── completeness.py    # deterministic event coverage evaluation
│   ├── accuracy.py        # deterministic telemetry/identity accuracy checks
│   └── delivery.py        # bounded exporter delivery-health certification
├── integrations/
│   ├── opentelemetry/     # OTel API instrumentation and propagation adapter
│   └── aws/               # CloudWatch/Application Signals intent and queries
├── config.py              # owner-local Base*ObservabilityConfig models
└── sampling.py            # provider-neutral sampling intent
```

Canonical code imports from these ownership paths. Package-root imports and the
former flat modules remain supported as compatibility APIs.

## What it provides

- Immutable operation, event, metric, content-capture, attribute, and
  correlation models built on `agentic_harness.shared.contracts.ImmutableSchema`.
- Owner-local `BaseJourneyObservabilityConfig`,
  `BaseTracingObservabilityConfig`, `BaseLogObservabilityConfig`,
  `BaseMetricObservabilityConfig`, `BaseAuditObservabilityConfig`,
  `BaseAwsObservabilityConfig`, and `BaseObservabilityConfig`, all extending
  `agentic_harness.shared.config.base.ConfigModel`.
- `Instrumentation.span()` / `operation()` with error status and exception
  recording.
- Active-span events plus Python logs carrying trace/span correlation fields.
- Counter and histogram recording with deny-by-default metric dimensions.
- Correlation context propagation through OpenTelemetry baggage and task-local
  context.
- Provider-neutral `JourneyContext` scopes for one application objective across
  synchronous, retried, durable, queued, and human-review execution.
- Plain-data span-link and continuation models that hosts may translate to
  their tracing implementation without an OpenTelemetry SDK dependency.
- Canonical identity, authorization, journey, credential, and response-release
  event definitions plus privacy-safe `CanonicalEvidence` projections.
- An adapter from canonical telemetry evidence into the generic
  `agentic_harness.shared.contracts.EvidenceEnvelope`; Observability does not redefine the
  shared exchange contract.
- Deterministic evidence-completeness evaluation for application-defined
  certification profiles.
- Provider-neutral `TelemetryAccuracyProfile` evaluation for trace/span shape,
  duration consistency, required span/component coverage, journey correlation,
  and stable privacy-safe identity references. Consuming live-certification
  adapters should poll bounded managed-delivery windows and retain partial
  observations on timeout so failures identify the exact missing hop or field.
- Provider-neutral `TelemetryDeliveryProfile` evaluation that separately proves
  every required exporter source was queried over the complete certification
  window and rejects terminal delivery loss or unavailable evidence. A clear
  query window is not treated as proof of item completeness; hosts must combine
  it with the normalized span/log/metric accuracy checks.
- Trusted inbound/outbound propagation helpers that accept only W3C trace
  context and explicitly allowlisted, bounded baggage. External baggage is
  ignored by default and `X-Amzn-Trace-Id` is never trusted by these helpers.
- A versioned query catalog for journey reconstruction, identity continuity,
  authorization investigations, and CloudTrail/Athena request joins.
- Reusable `complete`, `sampled`, and `local` sampling specifications that keep
  SDK head sampling, recorded-span ingestion, trace-summary indexing, and
  durable audit completeness separate.
- Declarative AWS destination, CloudWatch log-group, Transaction Search, and
  Application Signals models. They contain references and intent only; they do
  not create clients, configure exporters, or provision resources.
- Injected redactor, attribute enricher, metric dimension policy, and recorder
  seams.
- `InMemoryTelemetryRecorder` for deterministic tests without an SDK/exporter.
- `flush_traces()` for critical Lambda Web Adapter, job, and worker boundaries
  that must finish provider delivery before returning to the runtime.

## Safe default

Prompt text, model input/output, tool arguments/results, secrets, authorization
headers, and high-cardinality IDs are not accepted as generic telemetry
attributes by default. Content capture defaults to `none`. The strongest
available opt-in is `redacted`; there is intentionally no unrestricted raw
capture mode.

Metric attributes are stricter still: a `MetricDefinition` must explicitly list
low-cardinality `allowed_dimensions`. Correlation, session, tenant, user,
request, trace, and span identifiers are always rejected by the default metric
dimension policy.

## Basic use

```python
from agentic_harness.shared.observability import (
    ContentKind,
    CorrelationContext,
    MetricDefinition,
    MetricKind,
    OperationDefinition,
    OperationKind,
    correlation_scope,
    instrumentation,
)

obs = instrumentation("acme.agent-runtime", "1.0.0")
latency = MetricDefinition(
    name="agent.operation.duration",
    kind=MetricKind.HISTOGRAM,
    unit="ms",
    allowed_dimensions=frozenset({"operation", "status"}),
)

with correlation_scope(CorrelationContext(correlation_id="run-public-id")):
    with obs.operation(
        OperationDefinition(
            name="invoke_agent",
            kind=OperationKind.AGENT,
            provider_name="aws.bedrock",
            agent_name="consumer-supervisor",
        ),
        attributes={"deployment.environment": "production"},
        content={ContentKind.PROMPT: "not captured by default"},
    ):
        pass

    obs.histogram(
        latency,
        42.0,
        attributes={
            "operation": "invoke_agent",
            "status": "ok",
            "session_id": "dropped",
        },
    )
```

With no OpenTelemetry SDK/provider installed, these calls are no-ops except for
an explicitly injected recorder/logger. Installing and configuring an SDK later
does not require changing business instrumentation.

New integrations should prefer ownership-specific imports:

```python
from agentic_harness.shared.observability.config import BaseObservabilityConfig
from agentic_harness.shared.observability.context import JourneyContext
from agentic_harness.shared.observability.instrumentation import OperationDefinition
from agentic_harness.shared.observability.integrations.opentelemetry import instrumentation
```

## Trusted propagation

Treat transport correlation as untrusted input. At external ingress, preserve
only validated W3C trace context and create the journey/identity evidence
server-side. At a trusted internal boundary, explicitly opt in to the small
baggage allowlist:

```python
from agentic_harness.shared.observability import (
    PropagationBoundary,
    extract_trusted_context,
    inject_trusted_context_headers,
)

inbound_context = extract_trusted_context(
    request_headers,
    boundary=PropagationBoundary.EXTERNAL,
)

outbound_headers = inject_trusted_context_headers(
    {"content-type": "application/json"},
    propagation_context=inbound_context,
)
```

The default baggage policy permits only opaque journey, continuation, session,
run, and routing-correlation references. Identity, tenant, token, credential,
claim, authorization, and principal fields cannot be added to the reusable
allowlist.

## Query and AWS deployment specifications

The query catalog is executable only after a host supplies validated values:

```python
from agentic_harness.shared.observability.integrations.aws import JOURNEY_TIMELINE

query = JOURNEY_TIMELINE.render(journey_id="jrn_opaque")
```

AWS models describe what a deployment adapter should create or enable:

```python
from agentic_harness.shared.observability.integrations.aws import (
    AwsObservabilityTopologySpec,
    LogGroupOwnership,
    LogGroupRole,
    LogGroupSpec,
    LogRetentionDays,
    TransactionSearchSpec,
)

topology = AwsObservabilityTopologySpec(
    log_groups=(
        LogGroupSpec(
            role=LogGroupRole.APPLICATION,
            name="/agentic/example/production/application",
            ownership=LogGroupOwnership.APPLICATION,
            retention_days=LogRetentionDays.NINETY,
            field_indexes=("journey_id", "principal_ref", "decision_ref"),
        ),
    ),
    transaction_search=TransactionSearchSpec(enabled=True),
)
```

The consuming application/deployment owns concrete account, Region, ARN,
retention, sampling, access, encryption, SLO, and exporter choices. The
Observability package imports no AWS SDK and performs no network operation.

## Configuration ownership

The canonical reusable configuration models now live with the capability:

```python
from agentic_harness.shared.observability.config import BaseObservabilityConfig


class ApplicationObservabilityConfig(BaseObservabilityConfig):
    """Application-owned posture extending reusable Observability controls."""
```

The existing `agentic_harness.shared.config.features` definitions remain compatible during
the wider Config migration, but new Observability code should depend on
`agentic_harness.shared.observability.config`. This package depends only on Config's generic
`ConfigModel`; Config does not need to understand Observability internals.

## Cross-capability event schema registry

The canonical catalog intentionally contains stable telemetry definitions for
Identity, Policies, Durable, and response-release events. Observability owns
their safe event names, evidence fields, severity, lookup, and audit posture;
each producer owns emission and domain meaning. This provides one queryable
schema registry without making Observability own another capability's behavior or
requiring optional producer imports. See
[ARCHITECTURE.md](ARCHITECTURE.md) for the review boundary.

## Sampling profiles

- `complete`: records all application-created spans, ingests all recorded
  spans, retains complete durable audit, and independently bounds trace-summary
  indexing. This is the only network profile that may claim complete trace
  coverage.
- `sampled`: parent-based ratio sampling for ordinary operations with declared
  high-risk events that hosts should identify before span creation or preserve
  through a reviewed recording strategy. It never claims complete coverage.
- `local`: full in-memory recording with no network ingestion or indexing.

Sampling specifications are plain values. The host maps them to an
OpenTelemetry SDK sampler and AWS settings.

## Multi-trace journeys and evidence

A journey is an opaque application objective, not an authorization credential
and not necessarily one trace. Durable resumes and asynchronous handoffs create
new traces linked to their predecessor:

```python
from agentic_harness.shared.observability import (
    CanonicalEventName,
    EvidenceRequirement,
    IdentityEvidence,
    JourneyContinuation,
    SpanContextReference,
    canonical_evidence,
    evaluate_completeness,
    evidence_scope,
    instrumentation,
    new_journey_context,
)

journey = new_journey_context(phase="submitted")
identity = IdentityEvidence(principal_ref="opaque-principal")
started = canonical_evidence(
    CanonicalEventName.JOURNEY_STARTED,
    journey=journey,
    identity=identity,
)

obs = instrumentation("acme.workflow")
with evidence_scope(started):
    obs.event(started.event_definition())

continuation = JourneyContinuation.from_journey(
    journey,
    continuation_ref="opaque-checkpoint",
    predecessor=SpanContextReference(
        trace_id="1" * 32,
        span_id="2" * 16,
    ),
)
resumed_journey = continuation.resume(phase="review")
link = continuation.span_link()  # plain data; the host chooses how to export it

coverage = evaluate_completeness(
    [started],
    [EvidenceRequirement.canonical(CanonicalEventName.JOURNEY_STARTED)],
)
assert coverage.complete
```

Continuation state deliberately excludes principals, claims, tokens,
credentials, and authority. Resumed work must rehydrate and revalidate those
through the owning identity/policy integration.

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).
