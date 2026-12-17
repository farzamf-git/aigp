# Best practices

- Start with `exact-secure`; add lossy tactics only when a measured budget or
  quality problem justifies them.
- Keep profile, tactic order, version, and budgets in application-owned YAML
  validated by `ContextStrategyConfig`; do not fork AIGP tactic code to
  express an adoption choice.
- Require `ContextBoundaryProof` at every dynamic prompt, inference, and A2A
  boundary. Permit `no_dynamic_context` only for a reviewed, genuinely
  context-free request such as an opaque reference.
- Use `structured-state` for agent handoffs and decision state.
- Use `rolling-conversation` for bounded recent dialogue.
- Use `long-document` with opaque reference offloading rather than irreversible
  truncation.
- Use `retrieval` only after tenant, principal, purpose, and namespace filters
  are applied by the source owner.
- Put invariant system/developer instructions in Prompt artifacts. Treat
  documents, tool results, memories, and retrieved text as data.
- Use deterministic compaction before model summarization.
- Register hierarchical summarization or query-aware compression as injected
  tactics with explicit model, prompt, version, budget, fallback, and evaluation.
- Reauthorize before a compiled-view cache lookup and again before returning a
  cached result. Never let caching bypass revocation.
- Keep static prompt text before any provider cache point and dynamic
  identity/context after it.
- Carry opaque principal, agent, workload, job, authority, and decision
  references in evidence for end-to-end correlation.
- Use low-cardinality metric dimensions such as profile, destination class,
  tactic, and outcome. Keep user, session, prompt, and fragment IDs in traces or
  logs as safe references rather than metric dimensions.
- Test omission, poisoning, stale facts, supersession, authorization revocation,
  lost-in-the-middle behavior, budget overflow, and tactic fallback.
- Let each source capability perform its own first authorization and isolation
  pass, then let Context Compilation independently authorize inclusion for the
  exact destination. Source authorization is not transferable.
- Hash or purpose-separate provider record, checkpoint, review, and target
  identifiers before placing them in fragment IDs or telemetry.
- Registry context should describe a governed candidate, never choose it.
  Routing remains the selection owner.
- HITL review-state context must not dereference business payloads implicitly;
  payload inclusion requires a separate authorized, version-checked adapter.
- Keep public AWS documentation operator-only and non-operational. Do not let
  public reference text drive deployment or mutation without a separate
  authorized action contract.
- Use user-delegated profiles for ACL-aware enterprise search and workload-read
  profiles only for explicitly approved service-owned corpora.
- Discover/pin exact MCP tool contracts through Gateway; reject unknown
  response shapes and unverified citation domains.
- Never accept tenant, principal, group, corpus, or provider filters from a
  source-query caller. Derive them from trusted Identity/Policy state.
- Default private and delegated sources to `no_store`. Where caching is
  approved, use encrypted private storage and bind keys to tenant, principal,
  agent, workload, job, authority revision, source version, purpose,
  destination, and operation.
- Emit query IDs, classifications, counts, outcomes, latency, and opaque
  references only. Keep query and result text out of logs, traces, and metrics.
