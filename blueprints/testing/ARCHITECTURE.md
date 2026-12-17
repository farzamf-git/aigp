# Architecture

```text
capability manifests ──> catalog validation ──> dependency/profile planner
   │ provider_live_requirements                        │
   │                         ┌─────────────────────────┴──────────────┐
   │                         v                                        v
   │                immutable plan digest                    work-items.json
   │                         │
   │                         v
   │           local Git / gitless release identity
   │              agreement + cleanliness evidence
   │                         │
   │              ┌──────────┴──────────────────────────────┐
   │              v                                         v
   │  local command/callable adapters              injected provider adapters
   │  shell-free + explicit grants                 owned by the adopter
   │              └───────────────┬─────────────────────────┘
   │                              v
   │                 canonical LifecycleOrchestrator
   │                    │         │            │
   │                    v         v            v
   │             EvidenceWorkspace  lazy fenced  DeploymentPort
   │             atomic artifacts   lease at     teardown/audit
   │             + run checkpoint   mutation
   │                    │
   │                    v
   │             resource-manifest.json
   │             after each producing probe
   │
   └──> adopter mapping ──> passing provider evidence ──> joined certificate

application-owned declaration
   │ capability order + adapters + opaque assertions
   │ optional entrypoint contract + conformance probe
   │ provider-live requirement mappings
   v
ApplicationAdoptionManifest ──> catalog/adoption validation
   │                                  │
   └──────── contributed probes ──────┘
                                      v
                           composed application plan
```

Package publication preserves the same ownership path:

```text
blueprints/*/*/certification/manifest.json
                │ build-time exact-byte inclusion
                v
aigp-agentic-harness-testing wheel/sdist
                │ importlib.resources
                v
independent consumer catalog + stable catalog fingerprint
```

There is no second generated catalog to synchronize. A source checkout loads
and fingerprints capability-owned files directly and fails if any canonical
manifest is missing. An installed consumer with no `blueprints/` tree loads the
version-matched package resources and derives deterministic manifest and engine
fingerprints from immutable distribution content.

The provider-free deployment proof is separately composable:

```text
operation inventory ──────────────> IAM coverage
logical reference ownership ──────> producer/consumer validation
Dockerfiles + buildspecs ─────────> artifact parity
sanitized lifecycle states ───────> fake-clock replay
changed repository paths ─────────> impact + bounded canary requirements
                                      │
                                      v
                         application-owned preflight report
```

Dependency direction is one-way. `agentic_harness_testing` depends on the
exact matching Runtime and Delivery SDK releases and consumes the canonical
`agentic_harness` capability
catalog, consumes `agentic-deployment`'s public lifecycle plans/results, and
otherwise uses provider-neutral Python libraries. It cannot import Consumer
application, configuration, scripts, fixtures, or business models. Runtime
Runtime and Delivery capabilities never import `agentic_harness_testing`.

The local adapter registry resolves importable owner adapters where an AIGP
provides one. Legacy symbolic references are bound to capability-scoped focused
pytest groups. Multiple probes may cite one focused group, but the subprocess
runs once and every probe receives its own digest-bound result and sanitized
evidence reference.

Consumer adoption lives under `consumer/testing/`. It contributes business
fixtures and adapters through public contracts; it does not fork planning,
retry, evidence, execution, resume, resource checkpointing, lease, or cleanup
mechanics. `example_application.scripts.run_pipeline_e2e` is a thin Consumer-facing adapter that
translates the legacy step catalog into the canonical lifecycle contracts.

The adoption schema is reusable while its data remains consumer-owned.
`agentic_harness_testing` can prove that every selected capability has one
adapter, that a declared adapter entrypoint is paired with a contributed
conformance probe, and that every required provider-live obligation has an
evidence mapping. The consumer-owned probe imports the declared module and
checks its interface; AIGP does not import application code. It sees
Consumer PDF journeys only as opaque assertion identifiers, input references,
and expected classifications; interpretation stays in `consumer/testing/`.

Before any AWS mutation, the live-validation focused gate executes the
`deployment-contract` profile and the Consumer testing preflight. This keeps
reusable capability correctness and application adoption correctness as
separate reports while making both mandatory ancestors of deployment readiness.

Impact analysis expands capability fingerprint matches through dependent and
integration-edge consumers. It selects live obligations but never calls AWS;
the adopter maps them to concrete canaries and retains its complete E2E release
gate.

`EvidenceWorkspace` is the only lifecycle artifact boundary. It resolves every
relative artifact beneath the run root, rejects traversal or absolute-path
escapes, and publishes completed files with atomic replacement. The lifecycle
orchestrator checkpoints run state and merges each probe's typed resource
references into `resource-manifest.json`. Provider adapters journal a
deterministic resource intent before creation and replace it with the exact
provider reference as soon as one is returned, so an exception after creation
does not erase cleanup ownership.

Provider-live declarations follow the same ownership rule. A reusable
capability manifest declares the provider behavior that must be demonstrated.
The consuming application selects the concrete probes and scenarios, and its
certification join requires passing evidence for every selected declaration.
AIGP never embeds those application scenarios.

Managed evidence is normalized at the narrowest reusable boundary. The AWS
Testing integration coalesces equivalent direct-OTLP and X-Ray-translated span
rows while retaining conflicts. The provider-neutral context evaluator then
checks consumer-supplied destination and plan expectations without knowing
Consumer scenarios or reading prompt/document content.

Source identity follows the same boundary. The reusable package accepts local
Git, the canonical `.agentic-source.json` publisher marker, or an explicit
40-character release revision. It requires every available authority to agree
and never treats a CodeBuild S3 object-version ID as a Git revision. Consumer
preparation and certification consume this public resolver rather than
reimplementing repository inspection.

Plan identity includes the certification engine source and generated public
schemas in addition to capability-owned fingerprints. Resume cannot reuse an
older result after the planner, lifecycle, executor, adoption validator, or
schema contract changes.

Local execution uses an in-process fenced lease. Live adopters inject the
DynamoDB adapter; conditional updates preserve a monotonically increasing
fencing token and allow only the current owner/token to renew or release. The
orchestrator does not acquire a lease while running local or read-only probes;
it acquires one immediately before the first mutation and runs a bounded
background heartbeat guard at one third of the lease TTL while each mutating
probe is in flight. The guard stops and joins before the probe result is
accepted or checkpointed. A later mutation first revalidates ownership, and any
heartbeat or fencing loss converts the current probe to `FAIL`, prevents every
subsequent mutation, and makes stale success evidence non-resumable. Release
errors fail closed when no other exception is active; otherwise they are
attached to the primary exception without replacing it.

The DynamoDB adapter retains the exact conditional expressions and fencing
token semantics. Acquire, heartbeat, and release each permit one additional
attempt only for an explicit transient transport or DynamoDB service fault.
Conditional-check, authorization, validation, and configuration failures are
never retried.

Status handling is centralized in the orchestrator. Required failures stop
ordinary downstream probes. `DEGRADED` may remain resumable evidence in a
non-strict diagnostic run. In strict execution it cannot produce a passing
certificate. A diagnostic collector may declare `continue_on_degraded`, which
allows dependent family/global summaries to consume the complete result set;
the summary remains the enforcing failure boundary and an actual `FAIL` still
blocks.

Consumer's compatibility catalog adds a separate evidence-dependency graph.
Execution dependencies determine which probes a profile must run.
Evidence-only dependencies affect fingerprints and invalidation without
broadening an existing-deployment profile into a deployment. Invalidation walks
the complete causal graph rather than depending on catalog order. Every
application matrix is written under the manifest-selected immutable attempt.
