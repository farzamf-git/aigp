# Best practices

- Define a named, immutable, versioned `OrchestrationPlan`.
- Give every production step an explicit role, condition reference,
  dependencies, join semantics, operation, input/output contracts,
  authorization action, target, and context whitelist.
- Keep preconditions deterministic, side-effect free, and based on persisted
  state.
- Model repetition with `LoopPolicy`; never hide loops in prompt prose or cyclic
  dependency edges.
- Require a terminal maker-checker step with machine-readable acceptance
  criteria, distinct maker/checker roles, and independent identity and
  authority. Add prompt/model/tool/evidence independence for higher-risk work.
- Select `ExecutionLimits` in application configuration. Supply token, cost,
  tool, and retry totals through `ExecutionUsageProvider`; do not make
  orchestration query provider stores directly.
- Bind the AgentCore policy-session reference to the logical task or
  conversation and keep it distinct from the Temporal checkpoint/history.
- Record `ExecutionBinding` beside durable history and require replay or
  continue-as-new certification when graph, adapter, contract, authority, or
  worker versions change.
- Use `CoordinationEnvelope` for machine-control metadata. Keep task payloads in
  separately validated contracts and pass only opaque evidence references.
- Use bounded, signed `DynamicExpansionPolicy` manifests. Never let a planner
  invent undeclared targets.
- Maintain deterministic fault fixtures for all 14 MAST modes and make complete
  coverage a release gate.
- Use `StandaloneProfile` only for local/test or deliberately lightweight
  consumers. Use `ProductionProfile` for the complete platform adoption.
- Bind external controls through adapters; never import application or concrete
  capability implementations into orchestration.
- Keep authorization ahead of routing, caching, and invocation.
- Validate the whole parallel wave before starting any sibling.
- Preserve one opaque journey reference across retries and resumptions while
  allowing each resumed trace to have its own trace reference.
- Treat framework completion reports as untrusted evidence and reconcile them
  against governed node invocations.
- Keep compatibility re-exports temporary for callers; use ownership imports in
  new code.
