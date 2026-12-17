# Agentic Testing

`agentic_harness_testing` is the reusable certification SDK for
AIGP. It provides immutable contracts for plans, probes, budgets, attempts,
evidence, resources, leases, and results, plus compatibility helpers for
migrating an existing runner without importing an application. Its
`LifecycleOrchestrator` is the canonical executor for reusable and adopted
certification plans.

It does not contain consumer scenarios, documents, deployment names, policies,
or business assertions. Adoption testing belongs in the consumer repository
and consumes only this package's public API.

Release provenance is independent and local: candidate construction reads the
canonical repository identity from `blueprints/release/package-topology.toml`,
requires a clean Git worktree, and binds the exact revision into signed release
evidence.

## What it provides

- Versioned, immutable certification contracts.
- A versioned application-adoption contract that binds capability selection,
  one adapter per capability, optional callable entrypoint contracts with
  declared conformance probes, provider-live evidence mappings, opaque
  application assertions, and the contributed plan fragment.
- A consumer import-boundary validator that loads the reviewed public-API
  snapshot packaged with the Testing SDK, permits only its machine-readable
  module allowlist, and then requires explicit `__all__` exports.
- A context-boundary call validator that makes consumer CI reject model,
  prompt, or A2A calls lacking the required proof keyword.
- Application-neutral probe and plan representations.
- A canonical lifecycle orchestrator for dependency-aware execution, resume,
  strict status handling, mutation fencing, checkpoints, and cleanup delegation.
- Explicit diagnostic-collector continuation: a probe may allow downstream
  summaries to consume `DEGRADED` evidence under strict mode while `FAIL`
  remains blocking and the summary remains the enforcing gate.
- Bounded retry, token, mutation, time, and cost declarations.
- Digest-bound evidence and resource ownership records.
- A confined `EvidenceWorkspace` that rejects paths outside the run root and
  atomically replaces completed artifacts.
- A cumulative `resource-manifest.json` checkpoint updated before provider
  creation with deterministic intent and again as soon as exact references are
  known.
- Typed integration with Deployment-owned lifecycle plans and results.
- Compatibility projection for the existing live-validation catalog.
- Capability-owned `provider_live_requirements` that adopters must map to
  passing provider evidence without moving application scenarios into AIGP.
- Strict manifest loading, dependency closure, profile selection, and stable
  source/plan fingerprints.
- An embedded canonical catalog for independent installed consumers, with
  source-checkout strictness, deterministic content fingerprints, and no
  separately maintained generated manifest copy.
- Capability-aware change impact that expands through dependency and integration
  consumers, then selects only affected provider-live obligations.
- Provider-neutral IAM operation coverage and infrastructure-reference graph
  validation.
- Static Dockerfile and CodeBuild buildspec parity, including explicit
  generated-input preparation contracts.
- Deterministic lifecycle replay with sanitized states and a fake clock.
- Fail-closed source identity for both local Git worktrees and immutable,
  gitless release artifacts produced by the canonical S3 source publisher.
- Streaming redaction, immutable local evidence, bounded rendering, shared
  budgets, retry ceilings, and unchanged-failure refusal.
- Shell-free local command/callable execution with explicit model, mutation,
  business-side-effect, and command grants.
- A resumable `run` command that resolves all manifest adapters, memoizes
  identical capability commands, and emits sanitized JSON, Markdown, JUnit,
  command-evidence, and checkpoint artifacts.
- Atomic resume checkpoints, fenced leases, resumable orchestration, and
  fail-closed delegation to Deployment-owned soft/hard teardown.
- Deterministic `work-items.json` handoffs with ordered dependencies, ownership,
  write scope, budgets, evidence expectations, and concurrency keys.
- An injected-client DynamoDB lease adapter for cross-operator fencing of live
  mutations, with one bounded retry for explicit transient transport/service
  faults; local profiles continue to use the in-memory adapter.

The package makes no AWS or model call by itself. Provider behavior enters only
through injected adapters, and every mutation remains impossible without an
explicit execution policy plus `apply=True`. A mutation lease is acquired
lazily when the plan reaches its first mutating probe, so local and read-only
prerequisites do not require or hold a remote lease. In strict mode,
`DEGRADED` is a failed execution outcome and blocks downstream ordinary probes.
Only diagnostic collectors explicitly declaring `continue_on_degraded` may
continue to their summary gate; this does not convert degradation to success.

## Package structure

```text
contracts/       immutable plans, probes, evidence, budgets, leases and ports
adoption/        application-manifest validation against the AIGP catalog
                 plus static context-boundary call enforcement
catalog/         strict manifest loading and cross-manifest validation
planning/        dependency closure, profiles, fingerprints and change impact
evidence/        confined atomic workspace, sanitization, addressing/rendering
retry/           classification, budgets, attempts and unchanged-failure guard
execution/       local callable/command adapters and mutation policy
lifecycle/       canonical executor, resume, resource checkpoints, leases/cleanup
replay/          sanitized provider lifecycle fixtures and deterministic fake clock
deployment_contracts/
                  IAM operation and infrastructure-reference derivation
artifacts/        Dockerfile and CodeBuild buildspec parity scanning
work_items/      deterministic agent/operator handoff plans
integrations/    canonical AIGP catalog/FULL_PROFILE adapter
compatibility/   non-destructive legacy plan/manifest projection
source.py        immutable revision agreement and local cleanliness evidence
```

## Development checks

```bash
uv run --extra dev python -m agentic_harness_testing plan \
  --repository-root . --profile local
uv run --extra dev python -m agentic_harness_testing run \
  --repository-root . --profile local --capability contracts
uv run --extra dev python -m agentic_harness_testing run \
  --repository-root . --profile deployment-contract --strict
uv run --extra dev pytest -q blueprints/testing/tests
uv run --extra dev ruff check sdk/testing/src blueprints/testing/tests
uv run --extra dev python -m agentic_harness_testing schemas \
  --check --output sdk/testing/src/agentic_harness_testing/schemas
```

Local runs are content-bound to the generated plan and resume under
`build/certification/harness/<run-id>/`. Reusing the same run ID resumes only
passing evidence for the exact plan digest; changed source produces a different
plan and fails closed against stale checkpoints.

The source fingerprint includes both capability-owned files and the reusable
testing engine plus its generated schemas. A planner, lifecycle, executor, or
schema change therefore cannot resume evidence produced by an older engine even
when no capability package changed.

Independent consumers call `load_harness_catalog(application_repository_root)`.
When that root has no AIGP source tree, the loader uses the canonical
catalog bundled in the installed Testing SDK and derives capability and engine
fingerprints from immutable package content. Source checkouts continue to hash
the real capability files. `packaged_harness_catalog_fingerprint()` exposes the
release catalog digest for lockfiles and certification evidence.

Consumers should also run `validate_consumer_sdk_imports(...)` over production
and adoption-testing source roots. It parses lazy imports, rejects private and
wildcard imports, and requires every symbol to belong to a module's explicit
`__all__` compatibility contract.

Each bundle includes `source.json`, binding the exact Git revision to the plan
digest and recording worktree cleanliness. An adopter can therefore reject
uncommitted evidence and prove reusable and application artifacts came from one
revision. Local checkouts derive this evidence from Git. Gitless CodePipeline
artifacts derive it from `.agentic-source.json` or the explicit release
revision, reject S3 object-version IDs as Git identities, and fail closed when
multiple revision authorities disagree.

The reusable package does not provision a lease table. Consumers inject a
low-level DynamoDB client and table name into `DynamoDbLeasePort`. Live
consumers must retain lease tombstones so fencing tokens stay monotonic; do not
enable DynamoDB TTL on these records. The orchestrator acquires that lease only
immediately before the first probe authorized to mutate provider state. A
background guard renews it at one third of the TTL for the complete duration of
each mutating probe, then stops before the result is checkpointed. Ownership is
revalidated before a later mutation. Heartbeat or fencing loss invalidates the
current result, blocks every later mutation, and cannot leave a resumable
success checkpoint. Release failures remain visible without masking an
already-active primary exception.

## Provider-live requirements and preflight

Capability manifests declare provider-live obligations through
`provider_live_requirements`. These declarations state what must be proved, not
how a particular application performs the proof. An adopter maps every selected
requirement to one or more application-owned probe IDs and complete
certification fails closed unless the mapped evidence passes.

`deployment-contract` is the canonical executable pre-AWS profile. It includes
the reusable contracts, architecture, local behavior, integration, container,
preflight, and artifact phases while rejecting any probe that declares model,
business, or AWS-mutation side effects. The profile is therefore safe to run
before deployment readiness and can grow artifact-parity probes without
changing the live operator.

Adopters compose the lower-level validators into their own preflight. AIGP
accepts typed operation inventories, IAM patterns, logical reference graphs,
artifact preparation declarations, and sanitized lifecycle fixtures; it never
imports application roles, resource names, or deployed values.

The reusable `ApplicationAdoptionManifest` validates the opposite side of the
boundary. It requires an adopter to select known capabilities in profile order,
declare exactly one adapter for each, map every required provider-live
obligation, and contribute only opaque assertions and safe references. AIGP
Testing does not interpret the assertion kind or expected business result.
An adapter may additionally declare an application-owned module entrypoint and
the exact contributed probe that verifies its interface. The reusable schema
requires those fields together and rejects references to undeclared probes;
the consumer owns importing the module and checking the callable contract.
