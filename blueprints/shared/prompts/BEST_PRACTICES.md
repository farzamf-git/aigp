# Best practices

## Certification

- Use synthetic prompt sections and opaque references; never persist production
  prompt text in certification evidence.
- Let Prompts' contract probe own its `prompts -> contracts` and
  `prompts -> config` edges.
- Prove deterministic composition and governance locally before optional store,
  optimization, or model probes.
- Never import `agentic_harness_testing` from Prompt runtime modules.

## Artifacts and composition

- Construct sections with `PromptSection.of`; never supply a stale hash.
- Keep role, task, context policy, tool policy, termination, and output format
  in distinct sections.
- Preserve deterministic ordering and record the section manifest.
- Stamp `PromptReference.ref`, never prompt text, into logs and contracts.
- Keep application-specific variable rendering outside immutable artifacts.
- Use `compile_runtime_prompt` for dynamic Context views. Keep immutable
  instructions in `cacheable_prefix` and place authorized per-request context
  after the provider cache point.

## Resolution and lifecycle

- Register logical prompt aliases in `PromptReferenceCatalog` and validate them
  before publishing model targets or release manifests.
- Require referenced artifacts to resolve and constrain aliases to their
  compatible target names; an unknown or inactive reference fails closed.
- Keep active versions with the application or release authority.
- Use explicit versions for certification and rollback checks.
- Publish immutable versions; never overwrite a retained version to simulate
  rollback.
- Require Evaluation approval before activation in production.
- Treat AgentCore optimization as candidate/request-scoped input, not an
  activation authority.

## Governance

- Apply the same `PromptPolicy` during authoring, CI, publication, and runtime.
- Set total and section budgets and keep repeated/conflicting instructions at
  zero unless a temporary migration exception is documented.
- Treat the byte estimate as a stable governance ceiling, not provider billing.
- Persist only aggregate analysis and bounded finding codes.
- Never put prompt snippets or normalized instruction bodies in exceptions.

## Stores and caching

- Configure a local fallback for remote reads where availability requires it.
- Normalize backend failures to `PromptStoreError`; do not return empty text.
- Inject AWS clients and keep SDK loading lazy.
- Use a retained, versioned, SSE-KMS S3 bucket with blocked public access and
  least-privilege read/publish roles.
- Cache only immutable `(name, version)` artifacts.
- Do not let caching select a version, bypass governance, or activate a prompt.

## Identity and observability

- Pass only purpose-separated `SafeReference` values from Identity.
- Keep prompt text, variables, source paths, credentials, and raw principals
  out of evidence.
- Use `PromptLifecycleEvidence` through an injected telemetry sink.
- Keep telemetry fail-open and quality policy fail-closed.

## Configuration

- Import new prompt settings from `agentic_harness.shared.prompts.config`.
- Applications may subclass `BasePromptGovernanceConfig` to choose defaults;
  they should not redefine the portable fields.
- Keep bucket names and generated infrastructure references outside prompt
  content and source control where environment-specific.
- Do not place credentials in prompt configuration.

## Dependency hygiene

- Generic Prompt modules may depend on Contracts and `agentic_harness.shared.config.base`.
- Do not import application, Identity, Observability, Caching, Evaluation,
  Gateway, Guardrails, deployment, or script code.
- Add provider behavior under `integrations/<provider>` and implement a
  Prompt-owned protocol.
- Preserve package-root exports and compatibility facades during migration.
