# SDK changelog

Each entry covers the three coordinated distributions (`aigp-agentic-harness`,
`aigp-agentic-harness-delivery`, `aigp-agentic-harness-testing`), which share one
version. A version is released only when its receipt and consumer attestation
exist under `releases/` and `attestations/`.

## 1.0.0 (published 2026-12-17)

Covers the 98 commits under `sdk/` from `v0.4.4` to the release commit.

### Breaking changes

- **Compatibility facades removed.** The retired family
  `unused-compatibility-facades` in `deprecations.toml` removes 20 modules that
  were in the 0.4.4 public API baseline and 28 other facade modules. Each facade
  only re-exported another module. Import from the owner instead:

  | Removed module | Import from |
  |---|---|
  | `agentic_harness.control_plane.gateway.identity` | `agentic_harness.control_plane.gateway.integrations.agentcore_identity` |
  | `agentic_harness.core.catalog` | `agentic_harness.core.capabilities`, `agentic_harness.core.profiles` |
  | `agentic_harness.core.models` | `agentic_harness.core.adoption`, `agentic_harness.core.capabilities`, `agentic_harness.core.profiles` |
  | `agentic_harness.execution.orchestration.executor` | `agentic_harness.execution.orchestration.engines.local` |
  | `agentic_harness.execution.orchestration.models` | `agentic_harness.execution.orchestration.definitions` |
  | `agentic_harness.execution.orchestration.parallel` | `agentic_harness.execution.orchestration.definitions`, `agentic_harness.execution.orchestration.engines.local` |
  | `agentic_harness.execution.orchestration.ports` | `agentic_harness.execution.orchestration.engines.protocols`, `.evidence`, `.governance` |
  | `agentic_harness.governance.finops.dynamodb` | `agentic_harness.governance.finops.providers.aws.dynamodb` |
  | `agentic_harness.governance.finops.ledger` | `agentic_harness.governance.finops.providers.local.ledger` |
  | `agentic_harness.governance.finops.service` | `agentic_harness.governance.finops.reservations.service` |
  | `agentic_harness.governance.finops.sinks` | `agentic_harness.governance.finops.providers.aws.firehose`, `agentic_harness.governance.finops.providers.local.sinks` |
  | `agentic_harness.governance.guardrails.config` | `agentic_harness.shared.config` |
  | `agentic_harness_delivery.cd.compatibility.evidence` | `agentic_harness_delivery.cd.evidence` |
  | `agentic_harness_delivery.cd.errors` | `agentic_harness_delivery.cd.compatibility.errors` |
  | `agentic_harness_delivery.cd.state_machine` | `agentic_harness_delivery.cd.compatibility.state_machine` |
  | `agentic_harness_delivery.ci.conformance` | `agentic_harness_delivery.ci.gates.conformance`, `agentic_harness_delivery.ci.evidence.projections` |
  | `agentic_harness_delivery.ci.gate` | `agentic_harness_delivery.ci.gates.evaluation` |
  | `agentic_harness_delivery.ci.reports` | `agentic_harness_delivery.ci.evidence.reports` |
  | `agentic_harness_delivery.iam.observability` | `agentic_harness_delivery.iam.integrations.observability` |
  | `agentic_harness_delivery.iam.roles` | `agentic_harness_delivery.iam.contracts`, `agentic_harness_delivery.iam.documents`, `agentic_harness_delivery.iam.compatibility` |

  The other 28 facades (memory, evaluation, guardrails, routing and the rest
  listed in `deprecations.toml`) had no `__all__` in 0.4.4 and follow the same
  rule. No exported name was removed from a module that still exists.
- **Unregistered resource sweepers removed.** `ResourceSweeper.sweep_runtime`,
  `capture_runtime_ownership`, `sweep_capacity_provider`,
  `capture_capacity_provider_ownership` and `sweep_elasticache_replication_group`
  in `agentic_harness_delivery.deployment.teardown` were never registered or
  called. Hosts register their own cleaner on the `CleanerRegistry` returned by
  `build_aws_cleanup_registry`.
- **Runtime agent to Gateway authentication.** The Runtime agent calls the JWT
  Gateway with a Token Vault M2M bearer token instead of SigV4.
  `TokenVaultGatewaySigner.from_environ` reads the references the Runtime
  template sets.
- **boto3 and botocore pinned to 1.44.3** in `dependency-compatibility.toml`, so
  the Gateway rule fallback chain parses. Consumers adopt the pin through this
  release.

### Deprecations

- Client-side model route switching (`ModelRoute.switch_on`,
  `ModelRoute.max_switches`, `RouteTrigger` in `agentic_harness.core.control_catalog`,
  and `GatewayError.status_code`) is deprecated in 1.0.0 for review in 1.1.0. It
  is still read so old signed catalogs validate, and never written or used. Use
  `ModelRoute.gateway_fallback`, the native AgentCore Gateway fallback.

### Control plane

- Signed hub `ControlBundle` with a DynamoDB head commit point, paired with the
  `ControlCatalog` by ARN under one head (CTL-1, CTL-3).
- Hub and spoke bundles: `effective()` with one parent, a contradiction gate and
  spoke bundles signed with `hub_ref`; spokes only add (CTL-2).
- Hub and spoke Gateway policies, LOG_ONLY then ACTIVE, signed with the bundle
  (CTL-5); Cedar policies added and removed at run time with a reason and receipt
  (T10.11).
- Hub and spoke Bedrock Guardrails in the signed bundle, use-case content filters
  and a pinned `GuardrailVersion` (CTL-9, T7.2).
- Hub memory rules as bundle fields with add-only use-case strategies (CTL-8).
- Five budget levels held in one ledger transaction per component, a shared
  ledger table across clients and optional rate-limit counts (CTL-7). Control
  owns every budget and model request maximum; the Gateway reads them from the
  signed head (T10.3).
- Frozen v1 contracts for `ControlBundle`, `HookupKit`, `PlatformFactsReceipt`
  and `ConformanceReport` (X-0). Single owners for stage lists, Guardrail filter,
  Memory retention, denied actions, model IDs and AWS facts (T4.2).
- Gateway overrides v2 behind `GatewayOverridesSchema`; v1 is written until every
  interceptor reads v2.

### Execution

- Governed request admission on the shared Gateway, ApplyGuardrail on model
  routes, route disable and revoke, after-answer observations (EXE-2).
- Custom interceptor chain with version-pinned ARNs, a minimal envelope and
  re-validation (EXE-5).
- Executor retry, cancel, drain and rollback on the durable port, with a new
  Step Functions backend (EXE-9).
- Retry and settlement safety (EXE-6). HTTP model calls settle at provider token
  usage, not the approved maximum.
- Native AgentCore Gateway model fallback (`GatewayRule`) with stage-scoped model
  aliases. Model calls forward `aigp_session`.

### Identity and access

- Request envelope headers, verified Runtime headers and `_aigp` for Lambda tools
  (DR18).
- One role table and one Cognito recipe, `cognito_pool()`, with separation of
  duties (CON-1).
- AIGP IAM catalog, KMS key references and token catalog with ratcheted gates.
  Gateway execution role invokes only the approved use cases' tool functions.
- Policy engine fixes: exact Cedar principals, target-aware permits, paginated
  engine checks, convergence from `ListPolicies` pages, no `UpdatePolicy` for
  converged policies.

### Delivery and registry

- Hook-up kit generator with Access Analyzer checks, kit signing, a DSSE kit
  envelope and an MCP server kit type (BLD-1). The kit pins the docs manifest
  (DR26).
- Generic CI worker with local evidence labelled as such (BLD-2); the evidence
  model where Build submits and the Controller reviews (T7.9).
- CloudFormation review covers the complete change set with full property values.
- Agent Registry: record metadata in `customMetadata`, a risk tier, a record
  contract, operator search filters and a fail-closed `registry_search` agent;
  MCP `server.json` meets schema 2025-12-11.
- botocore client configs are built through the SDK `sdk_config`.

### Testing

- `aws_shapes` for SDK test fakes, and docstrings on the control bundle, fakes and
  unit test modules. No behaviour change.
