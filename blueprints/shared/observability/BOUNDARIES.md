# Boundaries

## Certification boundary

Observability owns its declarative manifest and consumer-side Contracts/Config
proofs. The Testing capability owns execution evidence and reports; the host owns
SDK/exporter setup and application adoption. Manifest registration never
captures content or emits telemetry, and runtime Observability modules must not
import `agentic_harness_testing`.

## In scope

- Generic operation, event, metric, content-capture, and correlation contracts.
- Provider-neutral journey scopes, span-link references, and continuation
  envelopes.
- Canonical event/evidence definitions and deterministic completeness checks.
- Provider-neutral bounded exporter-delivery requirements, observations, and
  evaluation; the host owns provider queries and reason-code normalization.
- Projection into, but not ownership of, the generic
  `agentic_harness.shared.contracts.EvidenceEnvelope`.
- OpenTelemetry API span/event/counter/histogram emission.
- Trace/log correlation fields and baggage propagation.
- Trusted baggage allowlists, inbound carrier sanitization, and safe
  propagation helpers.
- Versioned query definitions and typed rendering for supported investigation
  patterns.
- Provider-neutral sampling profile specifications.
- Declarative AWS destination, log-group, Transaction Search, and Application
  Signals specifications.
- Safe normalization, content minimization, metric-dimension bounding.
- Injected redactor, enricher, dimension-policy, logger, tracer, meter, and
  recorder seams.
- Deterministic in-memory normalized telemetry records for tests.
- Owner-local reusable Observability configuration models extending only
  `agentic_harness.shared.config.base.ConfigModel`.

## Out of scope

| Concern | Owner |
|---|---|
| OpenTelemetry SDK/provider setup | host application composition root |
| Resource/service/environment attributes | host deployment/runtime |
| Applying sampling and span/metric limits | host SDK configuration |
| Exporters, processors, readers, and flush/shutdown | host SDK configuration |
| ADOT collector, X-Ray, CloudWatch, OTLP, or other backend setup | deployment/operations |
| Domain-specific dashboards, alarms, SLOs, and runbooks | consuming application |
| Domain-specific correlation ID creation | consuming application |
| Durable checkpoint persistence and authority revalidation | durable/identity host integration |
| Translation of `SpanLink` into backend SDK types | host instrumentation adapter |
| Which evidence points an application profile requires | consuming application/core composition |
| Identity, authorization, and tenant policy | identity/policy modules |
| Guardrail detection and domain redaction rules | guardrail/application adapters |
| AWS clients and credentials | deployment/application adapters |
| Executing CloudWatch Logs Insights or Athena queries | operations/application adapters |
| Deciding which provider log sources and terminal signatures apply | consuming application |
| Provisioning AWS destinations and log groups | deployment adapters |
| Enabling Transaction Search or Application Signals | deployment adapters |
| Application-specific Observability settings and secrets | consuming application |
| Permanent ownership of Identity, Policies, or Durable event semantics | producing capability |

## Dependency rule

`agentic_harness.shared.observability` depends only on `agentic_harness.shared.config` for `ConfigModel`,
`agentic_harness.shared.contracts`, `opentelemetry-api`, Pydantic transitively through those
packages, and the Python standard library. It must not import application code,
consumer code, identity, guardrails, application settings, boto3/botocore,
deployment, tools, utilities, an OpenTelemetry SDK, or exporter packages.

## Integration seams

- Pass a domain redactor that returns a safe scalar or `None`.
- Pass an enricher for reviewed deployment/build/agent metadata.
- Pass a metric dimension policy when stricter environment-specific rules are
  needed; the library still performs final bounding/redaction.
- Configure global OTel providers in the host, or inject API-compatible
  tracer/meter objects in tests.
- Wrap externally meaningful IDs in `correlation_scope` at ingress and
  propagate baggage only through `TrustedBaggagePolicy`.
- Use `sanitize_inbound_headers`/`extract_trusted_context` before attaching
  transport context; external baggage is denied unless explicitly reviewed.
- Create opaque journey IDs server-side, bind safe evidence with
  `evidence_scope`, and translate portable links only in the host adapter.
- Select `EvidenceRequirement` instances in the consuming profile; this package
  evaluates coverage but does not prescribe domain workflow phases.
- Map `SamplingProfileSpec` and `AwsObservabilityTopologySpec` into concrete SDK
  and infrastructure settings at the composition/deployment boundary.
- Extend `agentic_harness.shared.observability.config.BaseObservabilityConfig` in the
  consuming application's configuration layer; do not move application values
  into this reusable package.
- Import new OpenTelemetry and AWS adapters from
  `agentic_harness.shared.observability.integrations`; use flat modules only for compatibility.

## Cross-capability event schema boundary

The canonical event catalog still names events emitted by Identity, Policies,
Durable, and response-release boundaries. Observability intentionally owns
their safe telemetry schema and lookup, while the producer owns emission and
domain semantics. Adding or changing such an event requires joint producer and
Observability review; it must not introduce an import from Observability back
to the producer or capture protected business content.
