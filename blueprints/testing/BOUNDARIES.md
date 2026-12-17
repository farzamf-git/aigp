# Boundaries

This package owns certification contracts, application-neutral planning,
bounded local execution policy, evidence/retry mechanics, resume orchestration,
manifest-adapter resolution, report rendering, and compatibility projection.
It also owns provider-neutral deployment-contract validators, static artifact
parity, deterministic lifecycle replay, and capability-impact planning.
It owns provider-neutral context-compilation evidence evaluation and
provider-specific normalization of managed telemetry representations; consuming
applications still own queries, business destinations, plan IDs, and expected
journeys.
`LifecycleOrchestrator` is the canonical plan executor. It owns dependency
progression, strict status interpretation, checkpoints, lazy mutation-lease
acquisition, resource-manifest merging, and cleanup delegation.
Diagnostic continuation is metadata on a probe, not an application-specific
exception: collectors may continue after degradation only so a summary can
enforce the complete matrix.

`EvidenceWorkspace` owns confinement and atomic publication for lifecycle
artifacts. Callers provide a run root and logical relative names; they do not
write lifecycle evidence to arbitrary filesystem paths.

It consumes `agentic-deployment`'s public immutable plans and results through a
typed port. Deployment remains the sole owner of lifecycle semantics and
provider execution.

Capability owners still own the tests selected by their manifest adapter.
Testing may resolve a compatibility reference to that capability's focused
test group, but it does not redefine capability behavior.

Capability owners also declare application-neutral provider obligations in
`provider_live_requirements`. The consuming application owns the concrete
provider adapters, scenarios, and mapping from each requirement to passing
evidence. Testing validates the join but does not import the application.

It does not own:

- capability behavior or provider adapters;
- Consumer step implementations, PDFs, HITL journeys, or expected business
  outcomes;
- deployment planning, teardown semantics, provider execution, or IAM execution;
- identity or policy authorization;
- observability storage;
- evaluation judgments;
- production runtime dependencies.
- application IAM bindings, reference declarations, artifact preparation
  recipes, lifecycle fixture content, or live-canary mappings.

Runtime and Delivery AIGP packages must not depend on
`agentic_harness_testing`.

Application entrypoints such as `example_application.scripts.run_pipeline_e2e` may adapt their
catalog and reporting format to the public lifecycle contracts, but must not
replace execution, resume, lease, evidence-workspace, resource-checkpoint, or
strict-status behavior.
