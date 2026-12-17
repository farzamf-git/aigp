# Boundaries

`agentic-health` owns:

- Scoped health vocabulary, freshness, producer/facet contracts, aggregation,
  dependency DAGs, fleet summaries and topology.
- Current signal persistence protocols and DynamoDB/in-memory adapters.
- Runtime V1/V2 readiness contract, process-local heartbeat scheduling,
  routing-gate and candidate-promotion decisions.
- Provider-neutral health/lifecycle evidence over Contracts protocols.
- Optional adapters that read AWS status or telemetry but do not provision it.

It does not own:

- Authentication or authorization; Identity/Policies protect APIs and pass an
  exact authorized `HealthScope`.
- Telemetry SDK/exporter setup; observability owns it.
- Component catalog data; Registry supplies stable references.
- Request transport; Gateway and Runtime own transport.
- Route selection, retry, failover, or circuit breaking; routing consumes health.
- Evaluation logic; evaluation publishes quality/drift signals.
- Durable workflow mechanics; durable execution publishes worker/backlog signals.
- Deployment of schedules, dashboards, alarms, canaries, SLOs, OAM links,
  CloudTrail selectors, DNS failover, or remediation. Health declares portable
  specs; Deployment and Observability materialize them.
- Application-specific dependency checks or business correctness fixtures.

The health core does not import or instantiate Identity, Observability,
Deployment, Registry, Routing, Gateway, Durable, Evaluation, or FinOps.
`HealthEvidence` receives an optional generic sink and caller-created opaque
references; telemetry failures never change persisted signals, snapshots,
liveness, readiness, or routing gates.

AIGP is this reusable package family. AWS “AgentCore
Harness” is a distinct managed AWS service and appears only as an optional
health subject.

## Certification ownership

Health certifies signal vocabulary, freshness, aggregation, persistence
semantics, producer/facet rules, and its provider projections. It does not own
proof that Routing excludes a target or CD blocks promotion; those consumers
register their own Health integration probes.
