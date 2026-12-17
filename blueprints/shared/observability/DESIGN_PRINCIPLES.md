# Design Principles

1. **API, not backend.** Business instrumentation depends on OpenTelemetry API;
   deployment owns SDK and backend choices.
2. **Data minimization.** No raw content mode exists. Sensitive and
   high-cardinality generic attributes are denied by default.
3. **Metrics are bounded by construction.** Dimensions require an explicit
   allow-list and pass a second safety filter.
4. **Correlation is not aggregation.** IDs belong in baggage, spans, and logs,
   never default metric dimensions.
5. **Policies are injected.** Applications provide domain-aware redaction,
   enrichment, and dimension decisions without creating reverse dependencies.
6. **Business execution wins.** Telemetry is fail-open by default, while
   application exceptions retain their original behavior.
7. **Test before export.** A deterministic normalized record stream makes policy
   behavior testable without an SDK, collector, or cloud account.
8. **Immutable public contracts.** Configuration and definitions are frozen
   value objects based on `agentic_harness.shared.contracts.ImmutableSchema`.
9. **A journey is not a trace.** Async, durable, retry, and human-review
   boundaries create linked traces under one opaque journey.
10. **Evidence is not authority.** Journey, trace, identity-reference, and
    continuation fields support investigation but are never authorization
    inputs.
11. **Composition preserves modularity.** Observability accepts only its own
    safe evidence model; it does not import Identity, application, cloud SDK,
    exporter, or domain packages.
12. **Propagation is an input-validation boundary.** External baggage is
    untrusted; internal baggage remains allowlisted, bounded, and non-authoritative.
13. **Sampling has separate planes.** Head recording, span ingestion, summary
    indexing, and durable audit completeness are never collapsed into one
    percentage.
14. **Cloud intent is not cloud control.** AWS specification models contain
    references and desired capabilities; deployment adapters own clients,
    credentials, provisioning, and activation.
15. **Queries are contracts.** Versioned templates declare required fields and
    validate parameters before a backend-specific adapter executes them.
16. **Folders express ownership.** Instrumentation, context, evidence, and
    provider integrations have separate public modules; compatibility facades
    never become new implementation homes.
17. **Configuration belongs to the capability.** Observability owns its
    `Base*ObservabilityConfig` models and depends only on Config's generic
    `ConfigModel`.
18. **Provider integrations are explicit and inert.** Importing AWS intent or
    OpenTelemetry API adapters never creates clients, providers, exporters,
    threads, or network activity.
19. **Event semantics belong to their producers.** The existing cross-capability
    catalog remains temporarily for compatibility; future Identity, Policies,
    and Durable events move only through coordinated owner changes.
