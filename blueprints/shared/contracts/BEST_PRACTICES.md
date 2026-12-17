# Best practices

## Certification

- Keep `certification/manifest.json` declarative, deterministic, and
  application-neutral.
- Use the local probe for schema behavior, the architecture probe for import
  and ownership boundaries, and the contracts probe for stable public shapes.
- Run certification through Testing capability adapters; never import
  `agentic_harness_testing` from Contracts runtime code.

## Schemas

- Subclass `ImmutableSchema` for value objects (identity contexts, authority
  records, audit events, contract envelopes) — frozen + `extra="forbid"` catches
  typos and out-of-contract keys at construction.
- Subclass `BaseSchema` for records mutated through a pipeline; it validates on
  assignment so an in-place update can't silently corrupt the record.
- Reuse `ExtractedValue`, `ConfidenceLevel`, and `ApprovalStatus` instead of
  re-declaring equivalent enums/wrappers per domain.

## Component contracts

- Give every cross-component boundary a `ComponentContract` with an explicit
  `version`; bump the version when the interface changes so a registry can track
  compatibility.
- Reference input/output schemas by name/id (`input_schema_ref`), don't embed
  domain types — this keeps contracts payload-neutral and dependency-free.
- Correlate messages with `ContractEnvelope.correlation_id` so a boundary hop
  joins the run's trace.

## Typed agent handoffs

- Use `AgentInvocation` for agent-to-agent calls instead of passing a raw chat
  transcript or framework object. Validate its `payload` against
  `contract_ref` at both ends.
- Bind each handoff with `BoundAgentContract`; keep concrete Pydantic request
  and result models in the consuming application. Validate before transport,
  after receipt, before returning, and after receipt of the outcome.
- Resolve inbound handoffs from an `AgentContractCatalog`; never select a
  schema from an untrusted payload field without matching the expected target.
- Require response invocation id, correlation id, contract reference, and
  identity references to match the request. A valid result under the wrong
  invocation is still invalid.
- Propagate only purpose-separated `SafeReference` identity values. Never put
  access tokens, credentials, raw subject identifiers, or policy documents in
  `identity_references`, `payload`, or context metadata.
- Return exactly one discriminated outcome: `success`, `error`, `needs_input`,
  or `accepted_async`. Branch on `outcome`; do not infer control state from
  prose.
- Keep error messages bounded and safe for the receiving trust boundary.
  Preserve internal exceptions in the owning service's protected telemetry.
- Use `needs_input.requirements` as a typed resume contract, and use the opaque
  operation reference plus `status_contract_ref` to track async work.
- Keep transport metadata such as delegated identity beside the domain payload.
  Validate the domain object first, then let the runtime consume the sidecar;
  do not add transport fields to every application's domain schema.

## Interface and structured-output contracts

- Build every externally visible definition with
  `InterfaceContract.from_models` from strict application-owned Pydantic
  models. Do not hand-maintain divergent OpenAPI, MCP, tool, and model-output
  schemas.
- Give API and MCP projections of the same capability a common
  `semantic_operation`, even when their transport envelopes differ.
- Declare stable error codes and status codes on the contract. API projections
  publish them as strict `application/problem+json` responses; implementations
  must emit the same code, retryability, status, and media type.
- Treat internal Lambda tools as external boundaries: derive strict input and
  output definitions plus MCP behavior hints from the same contract. When a
  managed Gateway supports fewer schema keywords, project mechanically and
  repeat full canonical validation in the target.
- Publish `contract.ref` in Gateway/Registry records, OpenAPI extensions,
  traces, evaluation evidence, and release artifacts.
- Run `compare_contracts` in CI against the previously released catalog.
  Removed fields/errors, narrowed enums, type changes, and new required inputs
  are breaking.
- Validate model output before it enters application state. Any bounded repair
  must be revalidated and cannot bypass identity, policy, guardrail, or
  sensitive-field rules.
- Keep provider-specific schema reduction in the provider adapter. Never edit
  the canonical definition merely because one managed target accepts fewer
  keywords.

## Guardrails

- Implement the `Guardrail` protocol in the engine (`agentic_harness.governance.guardrails`), and
  expose a `GuardrailSpec` so the guardrail can be listed/registered without
  importing the engine.
- Prefer binding guardrails to a prompt *section* (`PromptBinding.section`) over
  the whole artifact when only one section (e.g. `safety`, `output_format`) is
  the relevant boundary.
- Keep `GuardrailResult.findings` PII-free — detector names, policy ids, and
  redaction locations, never the matched PII values.

## Context firewall

- Build one `ContextFirewall` from the app's per-component allowlists and inject
  a PII scanner (wrap `agentic_harness.governance.guardrails.scan`); reuse it at every boundary.
- Let it fail closed. Only pass `strict=False` at a call site you are actively
  debugging, and never as a permanent setting.
- Validate the *scoped* snapshot that actually crosses the wire — the same dict
  the boundary transmits — so validation and transmission can't diverge.
- Add nested `allowed_paths` to sensitive container roots. A path such as
  `history.*.outcome` permits the named field for each list item; a named
  container path permits its subtree. Roots not represented in
  `allowed_paths` preserve top-level-only behavior for gradual adoption.
- Configure both serialized-byte and estimated-token budgets. The built-in
  estimator is dependency-free and intentionally approximate; inject the
  deployed model's tokenizer when exact accounting matters.
- Export or log `ContextFinding` objects rather than context samples. Findings
  contain only codes, structural locations, counts, and limits.

## Dependency hygiene

- Never import `app`, `agentic`, `deploy`, `scripts`, `tools`, root `utils`, or
  another AIGP capability from here. The architecture boundary test enforces it.
- Add new shared primitives here only when at least two consumers need them;
  keep single-consumer types with their consumer.
- Use ownership imports internally (`agentic_harness.shared.contracts.interfaces`,
  `agentic_harness.shared.contracts.agents`, and so on). Package-root and former flat imports
  are compatibility APIs for consumers, not implementation locations.
- Keep compatibility facades as explicit re-exports. Do not add validation,
  transformation, storage, or provider behavior to a facade.

## Evidence

- Put domain event definitions with the domain owner; use `EvidenceEnvelope`
  only for bounded cross-package exchange.
- Create `SafeReference` values through a trusted identity-owned
  `ReferenceFactory`; never place raw principals, tokens, prompts, or payloads
  in evidence.
- Negotiate evidence versions explicitly with `SchemaVersion`; do not infer
  compatibility from package versions.
- Inject telemetry and audit sinks through the structural ports. Contracts must
  not select CloudWatch, OpenTelemetry, DynamoDB, or another backend.

## Production agent operating patterns

- Define the handoff contract even while agents are co-located. A future remote
  split must not inherit full parent state, chat history, or framework objects.
- Treat nested collections as separate disclosure decisions. Allowlist exact
  paths such as `history.*.outcome`, not the whole container.
- Measure the serialized handoff that actually crosses the boundary and enforce
  byte, token, and field-count budgets before transport.
- Keep correlation and causation distinct: correlation joins the objective;
  causation identifies the exact upstream action that produced the handoff.
- Prefer the contract's exact `semantic_operation` over natural-language
  classification when the caller already selected an API method, MCP tool, UI
  action, event type, or scheduled operation.
