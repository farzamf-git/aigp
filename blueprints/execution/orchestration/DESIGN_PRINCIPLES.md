# Design principles

- **Govern the graph; do not replace the scheduler.** Strands and durable
  backends remain execution engines.
- **One versioned plan.** Planner vocabulary, fixed order, framework adapters,
  durability, evidence, and validation derive from the same definition.
- **Controls remain owned by their capabilities.** Orchestration invokes ports at
  boundaries and never copies their implementation.
- **Fail before partial dispatch.** Validate topology, metadata, targets, and the
  complete production control set before work starts.
- **Explicit context contracts.** Delegation uses a field whitelist rather than
  inherited ambient state.
- **Identity and authorization precede cache or invocation.** A cache hit never
  broadens authority or bypasses policy.
- **Planners are untrusted.** Unknown, repeated, terminal, or ineligible choices
  cannot execute.
- **Loops are declared and bounded.** Cyclic dependency edges are rejected.
- **Limits are composed, not copied.** Orchestration owns structural counters
  and the continue/stop decision; FinOps, Gateway, inference, and Durable
  Execution own cost, traffic, usage, retry, and persistence mechanisms.
- **Control flow is typed.** Natural language may be task data, but it cannot be
  the source of routing, authorization, completion, retry, or acceptance.
- **Maker and checker are separate.** Production terminal nodes explicitly
  declare maker roles, checker role, acceptance criteria, and required
  independence dimensions.
- **MAST is diagnostic.** Its 14 modes label tests, traces, health, and
  evaluation evidence; it never replaces the scheduler or failure handler.
- **Replay identity is explicit.** Graph digest, contract bundle, authority
  version, adapter version, worker build, and policy-session reference are bound
  to durable history.
- **Evidence contains references, not payloads.** Errors are reduced to stable
  classes; identity and journey values are opaque references.
- **Local remains useful.** Reference engines are dependency-light and suitable
  for fast deterministic tests.
