# Architecture

The declarative manifest under `certification/` fingerprints Observability and
names local, architecture, and contract adapters. Observability owns the
consumer-side proofs for Contracts evidence shapes and Config models. The
Testing capability executes these adapters externally; registration does not
configure providers, exporters, collectors, credentials, or AWS resources.

```text
                   consuming application
                           |
          +----------------+----------------+
          |                |                |
          v                v                v
  instrumentation/       context/        evidence/
  models + policies      journey          models
  stable API             correlation      catalog
  test recorder          identity refs    records
                         continuation     completeness
                                          accuracy
                                          delivery health
          |                |                |
          +----------------+----------------+
                           |
                         config.py
               owner-local reusable posture
                           |
             +-------------+-------------+
             |                           |
             v                           v
 integrations/opentelemetry/     integrations/aws/
 API emission + propagation      declarative topology
             |                   and query contracts
             v                           |
 host-owned OTel SDK/provider      host deployment adapter
 processors/exporters/ADOT        clients/IaC/CloudWatch
```

## Ownership layers

1. **Instrumentation** owns immutable operation/event/metric/record models,
   normalization policies, the stable SDK surface, and deterministic test
   recording.
2. **Context** owns task-local journey, correlation, identity-reference, and
   continuation state. It never treats evidence references as authority.
3. **Evidence** owns safe projections, canonical records, catalog lookup,
   deterministic event completeness, provider-neutral telemetry accuracy, and
   bounded exporter-delivery evaluation. The host supplies normalized
   observations, exact query windows, and expected opaque references; the
   reusable package does not query a provider.
4. **OpenTelemetry integration** translates those generic contracts to the
   OpenTelemetry API and exposes an explicit host-invoked flush hook. It does
   not install an SDK, configure a global provider, create an exporter, or
   automatically own process lifecycle.
5. **AWS integration** owns immutable CloudWatch/Application Signals topology
   intent and typed CloudWatch/Athena query contracts. It imports no AWS SDK.
6. **Configuration** owns the reusable `Base*ObservabilityConfig` hierarchy and
   depends only on `agentic_harness.shared.config.base.ConfigModel`.
7. **Sampling** remains provider-neutral intent mapped by host composition to
   concrete SDK and AWS mechanisms.

## Compatibility surfaces

```text
Former path                              Canonical owner
agentic_harness.shared.observability.models         -> instrumentation.models
agentic_harness.shared.observability.policies       -> instrumentation.policies
agentic_harness.shared.observability.testing        -> instrumentation.testing
agentic_harness.shared.observability.journey        -> context.journey
agentic_harness.shared.observability.correlation    -> context.correlation
agentic_harness.shared.observability.identity       -> context.identity
agentic_harness.shared.observability.continuation   -> context.continuation
agentic_harness.shared.observability.propagation    -> context.propagation
agentic_harness.shared.observability.events         -> evidence.catalog
agentic_harness.shared.observability.completeness   -> evidence.completeness
agentic_harness.shared.observability.queries        -> integrations.aws.queries
agentic_harness.shared.observability.aws            -> integrations.aws
```

`agentic_harness.shared.observability.instrumentation` and
`agentic_harness.shared.observability.evidence` are now ownership packages that directly
preserve the former public APIs.

## Journey relationship

```text
Journey jrn_opaque
├── Trace A: ingress and authentication
├── Trace B: document processing
├── Trace C: agent/tool execution
├── Trace D: human review
└── Trace E: authorized response release

Trace boundaries carry:
JourneyContinuation
├── journey/session/application references
├── opaque continuation reference
├── attempt and phase
└── predecessor SpanContextReference -> provider-neutral SpanLink
```

The journey and predecessor references are evidence only. They never establish
identity, authorization, or authority. Host composition revalidates those
concerns at every resumed boundary.

## The call stack

`Instrumentation.span` (aliased as `.operation`) is the primary entry. The
stable type is exported by `instrumentation.api`; its current implementation
lives in `integrations.opentelemetry.instrumentation`.

```text
Instrumentation.span(operation, *, attributes, content)   # @contextmanager
├─ self._operation(operation)                             # str -> OperationDefinition (pydantic ValidationError not suppressed)
├─ self._operation_attributes(definition, attributes, content)
│  ├─ static_attributes + definition.semantic_attributes() + caller attributes
│  ├─ self._enricher(operation, combined)                 # injected AttributeEnricher (fail-open)
│  ├─ self._sanitize(..., allow_high_cardinality=False)   # self._redactor per value; drop high-cardinality
│  ├─ self._content_attributes(content)                   # ContentCaptureMode; redacted via self._redactor
│  └─ self._correlation_attributes()                      # current_correlation().as_attributes()
├─ with self._otel_span(definition, normalized) as otel_span:
│  └─ self._tracer.start_as_current_span(name, kind=_SPAN_KINDS[span_role], record_exception=False)
│     └─ [start fails] _handle_instrumentation_error(); span = trace.INVALID_SPAN
│  ├─ try: yield otel_span                                # host business code runs here
│  ├─ except BaseException as exc:
│  │     ├─ self._mark_error(otel_span, exc)              # set_status(StatusCode.ERROR)
│  │     ├─ self._record(TelemetryRecord(SPAN, status="error", error.type=...))
│  │     └─ raise                                          # application exception never swallowed
│  └─ else: self._record(TelemetryRecord(SPAN, status="ok"))
└─ self._record(...) -> self._recorder.record(record)     # injected TelemetryRecorder (fail-open if None)

Instrumentation.event(event, *, attributes)
├─ self._sanitize(...) -> trace.get_current_span().add_event(name, attrs)   # guarded
├─ self._logger.log(_LOG_LEVELS[severity], name, extra=trace_log_correlation())
└─ self._record(TelemetryRecord(EVENT, status=severity.value))

Instrumentation.counter / .histogram(metric, value, *, attributes)
├─ self._metric(metric, kind)                             # kind mismatch -> raise ValueError
├─ counter only: negative value -> raise ValueError       # histograms permit negative values
├─ self._metric_attributes(...) -> self._metric_dimensions(...)  # injected MetricDimensionPolicy
├─ self._meter.create_counter|create_histogram(...) (cached); instrument.add|record(value, dims)  # guarded
└─ self._record(TelemetryRecord(COUNTER|HISTOGRAM, value))

# fail-open gate around every injected seam:
_handle_instrumentation_error() -> [not config.fail_open] raise   # else swallow
```

## Failure behavior

The default is fail-open: failures in an injected policy, logger, recorder, or
OpenTelemetry implementation do not fail business execution. Application
exceptions are never swallowed; they are recorded on the span and re-raised.
Set `InstrumentationConfig.fail_open=False` in test/debug environments when
instrumentation failures should be surfaced.

## Provider ownership and import behavior

The host composition root chooses resource attributes, service name, sampling,
limits, processors, propagators, exporters, collector configuration, and
shutdown/flush lifecycle. This keeps the library reusable across ADOT/X-Ray,
OTLP, Prometheus-compatible, and local test deployments.

For a freeze-prone host, the application explicitly invokes `flush_traces()`
at a critical boundary. With a synchronous, bounded collector exporter, the
host does not return until the provider-to-collector handoff and collector
delivery attempt finish or reach the declared deadline.

All package imports are inert: no AWS client, OpenTelemetry SDK provider,
exporter, collector, thread, credential lookup, or network request is created.
The OpenTelemetry integration uses API-level no-op defaults until the host
installs a provider.

```text
SamplingProfileSpec                AwsObservabilityTopologySpec
├── head sampler intent            ├── destination references
├── recorded-span ingestion        ├── log-group specifications
├── trace-summary indexing         ├── Transaction Search intent
└── durable-audit completeness     └── Application Signals/SLO intent
             |                                  |
             +---------------+------------------+
                             |
                    host composition/deployment
                             |
             OTel SDK / ADOT / CloudWatch / CloudTrail
```

These specifications do not import an OpenTelemetry SDK, exporter, AWS SDK, or
infrastructure framework. They are validation contracts, not control-plane
implementations.

## Durable certification evidence

AIGP defines the provider-neutral evidence shape; the consuming
application owns persistence and infrastructure. Consumer provisions a retained,
KMS-encrypted DynamoDB run-metrics table beside application state. The live
validator writes one immutable trace snapshot per certification attempt and
persists the same run-level latency breakdown to that table.

```text
live consumer journey
        |
        v
X-Ray / correlated CloudWatch evidence
        |
        +--> attempts/<attempt-id>/trace-evidence.json
        |             |
        |             +--> all certification families in that attempt
        |
        +--> retained DynamoDB run-metrics table
                      |
                      +--> bounded operational queries and later audits
```

The attempt snapshot prevents separate certification families from observing
different ingestion windows. The retained table makes evidence available after
ephemeral validation resources are removed. Neither location stores prompts,
documents, credentials, raw identity claims, nor authorization tokens.

Telemetry correctness has two independent gates:

```text
normalized provider records              exporter/collector producer logs
            |                                         |
            v                                         v
TelemetryAccuracyProfile                 TelemetryDeliveryProfile
component + identity + timing             exact window + route health
            |                                         |
            +-------------------+---------------------+
                                |
                  host live-certification decision
```

The delivery contract accepts a host-normalized `clear` result only after the
complete declared window was queried and no terminal rejection was found. This
does not prove item completeness. Conversely, complete spans do not erase a
terminal collector rejection. A production certification requires both.

## Cross-capability event schema registry

The canonical catalog intentionally owns stable, privacy-safe telemetry
definitions for events emitted by Identity, Policies, Durable, and
response-release boundaries. This is schema ownership, not domain ownership:
Observability defines the event name, safe evidence fields, severity, and
durable-audit requirement; the producing capability decides when to emit it and
what the underlying domain decision means.

Keeping the telemetry vocabulary here gives operators one queryable event
registry and lets a-la-carte Observability resolve schemas without importing
optional producers. New cross-capability events require review by both the
producer and Observability, must contain no protected business payload, and
must preserve package dependency direction.
