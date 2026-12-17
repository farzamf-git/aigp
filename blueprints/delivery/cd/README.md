# agentic-cd

`agentic-cd` is the reusable governance and orchestration layer for continuous
delivery of agentic systems. It promotes the exact signed deployables produced by
CI, evaluates environment policy, deploys an isolated candidate through an
injected deployment port, observes the cutover, and either finalizes or restores
an exact rollback point.

> **Target (plan EXE-1, EXE-4, CTL-3):** CD runs in Execution as the per-stage hook-up flow (one Step Functions flow for apply and bind) plus stage promotion, from the Control CI/CD baseline; spokes add or tighten steps, never remove them. The CodePipeline adoption described below is today's consumer path. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

The promotion core is deliberately not an AWS client. AWS-native adapters can
implement its protocols with CodePipeline, CodeBuild, CloudFormation, AgentCore
Runtime, CloudWatch, and the reusable `agentic-deployment` package. The core
contains no `boto3` import and no workload-specific code. CD does own the
provider integration for detached AWS Signer verification and the pinned
detached-verifier tool because signature trust is part of release verification,
not application deployment.

## What it does

- Verifies and authorizes promotion of immutable, digest-bound deployables
  approved by CI.
- Can require one signed certification tuple that binds the exact AIGP
  plan, adopter certification, source fingerprint, evaluation
  evidence, and release artifact.
- Coordinates candidate deployment, pre/post gates, atomic cutover, bounded
  observation, finalization, and rollback through injected adapters.
- Can require the candidate to report exactly the approved artifact IDs,
  immutable references, digests, and media types—rejecting substitutions,
  omissions, and undeclared additions.
- Records identity-aware promotion evidence while leaving AWS deployment
  mechanics and workload thresholds to their owning layers.
- Defines `VerificationScope.FULL` and
  `VerificationScope.RELEASE_POINTER` so a verifier states exactly what it
  proved without claiming workload alarms or exact applied-artifact binding
  from a release-pointer-only check.
- Materializes that choice as one immutable `VerificationContract`; the CD
  profile resolves adopter input into the contract and deployment plans carry
  the same contract into independent verification.
- Owns the detached-signature integration and verifier tool that validate
  payload/signature digests, AWS trust identity, signing job/profile binding,
  and revocation status.

## Certification

`certification/manifest.json` registers promotion/state-machine, certification
binding, and exact artifact-binding proofs plus consumer-owned edges to CI, Deployment,
Evaluation, Health, Identity, Observability, and Policies. Provider-live
promotion remains an adopter-supplied port implementation.

## Ownership-based package layout

| Folder | Owns |
| --- | --- |
| `contracts/` | Provider-neutral release, certification, deployable, candidate, request, result, gate, and evidence schemas |
| `policy/` | Certification/artifact-binding rules, transition policy, and policy errors |
| `orchestration/` | Deterministic promotion coordinator and execution helpers |
| `evidence/` | Privacy-safe evidence projection and recorder adapter |
| `integrations/` | Provider ports plus the CD-owned detached-signature verification adapter |
| `profiles/` | Reusable CD configuration defaults |
| `compatibility/` | Explicit facades preserving the package and historical module import surfaces |
| `tools/detached-signature-verifier/` | Pinned, independently testable verifier executable/container source |

New code should import from the ownership package that defines the capability,
for example `agentic_harness_delivery.cd.contracts`, `agentic_harness_delivery.cd.policy`, or
`agentic_harness_delivery.cd.orchestration`. Existing `from agentic_harness_delivery.cd import ...` and historical
`agentic_harness_delivery.cd.models`, `agentic_harness_delivery.cd.coordinator`, `agentic_harness_delivery.cd.protocols`
and `agentic_harness_delivery.cd.config` imports
remain supported through compatibility facades.

## Configuration ownership

`agentic_harness_delivery.cd.config` owns the reusable `BaseCdConfig` settings. Consumer
subclasses and composes them in `src/example_application/configs/settings.py`; `agentic-config`
provides shared configuration primitives, not CD promotion policy.

## Responsibilities

| Concern | Owner |
| --- | --- |
| Promotion policy, gate ordering, state transitions, rollback decision | `agentic-cd` |
| CloudFormation, ECR, runtime and other AWS deployment mechanics | `agentic-deployment` plus injected adapters |
| Building, evaluating, signing and publishing the release | CI |
| Workload resource names, environment thresholds and concrete gate bindings | Consuming application |

## Governed flow

```text
signed CI release + certification tuple
      |
      v
verify exact evidence/provenance -> authorize promotion -> pre-deploy gates
      |
      v
capture rollback point -> deploy candidate -> post-deploy gates
      |
      v
pre-promotion gates -> atomic cutover -> bounded observation
      |
      +---- healthy ----> finalize ----> succeeded
      |
      +---- fault ------> rollback ----> rolled_back / rollback_failed
```

All external behavior is injected:

- `ReleaseVerifier` validates signature, manifest, deployable provenance, and
  the content bytes referenced by the certification-suite digests.
- `PromotionAuthorizer` binds identity and policy enforcement.
- `PromotionGateEvaluator` binds contracts, evaluation, health, FinOps,
  registry, gateway, policy, guardrail, prompt and durable-workflow checks.
- `CandidateDeploymentPort` composes deployment mechanics.
- `CandidateObserver` aggregates health, alarm and evaluation signals over the
  configured observation window.
- `PromotionRecorder` mirrors evidence and transitions to observability or an
  audit store; the returned result remains authoritative if the mirror is down.
- `EnvelopePromotionRecorder` projects those records into provider-neutral
  `EvidenceEnvelope` events using application-supplied, purpose-separated
  `SafeReference` values.

## Minimal composition

```python
from agentic_harness_delivery.cd import PromotionCoordinator

coordinator = PromotionCoordinator(
    verifier=release_verifier,
    authorizer=promotion_authorizer,
    gate_evaluator=gate_evaluator,
    deployment=deployment_adapter,
    observer=candidate_observer,
    recorder=audit_recorder,
)
result = coordinator.execute(request, production_policy)

if not result.succeeded:
    raise RuntimeError(f"promotion ended in {result.state}")
```

The deployment adapter should be idempotent for `promotion_id`. It can call
`agentic-deployment` for CloudFormation and image/runtime mechanics while
returning only the opaque `CandidateDeployment`, `RollbackPoint`, and evidence
contracts defined here. When `EnvironmentPolicy.artifact_binding_mode` is
`EXACT`, it must also return every applied `DeployableArtifact`. The coordinator
compares that set with `SignedReleaseReference.deployable_artifacts` before any
post-deploy gate or cutover.

Post-deploy verification must use the `VerificationContract` resolved by
`BaseCdConfig`. `FULL` requires both workload-alarm verification and exact
approved-versus-applied artifact binding. `RELEASE_POINTER` sets both claims to
false and proves only the release pointer and its allowed metadata; it must not
emit successful workload-health, alarm, or exact-deployment claims. An adopter
may select a scope, but it cannot redefine the claims attached to that scope.

The contract is persisted in the deployment plan. Independent verification
uses that persisted value as its authority. A legacy environment or CLI value
is accepted only as an adapter and must resolve to the identical contract.
Offline verification is a non-certifying preflight; only live verification can
satisfy the contract's provider claims.

## Certification-suite binding

`CertificationSuiteBinding` is the reusable CD-side join contract. It contains
only canonical SHA-256 digests and source identity:

- AIGP certification-plan digest;
- consuming-application workload-adoption digest;
- evaluation evidence digest;
- source revision and deterministic source fingerprint;
- signed release-artifact digest.

These five fields deliberately match CI's provider-neutral certification
evidence wire shape: `policy_id`, `harness_plan_digest`,
`workload_adoption_digest`, `source_fingerprint`, and
`evaluation_evidence_digest`. The consuming application may be Consumer or any
other adopter; CD never imports
its package. The producer stores the evidence and places the tuple in the signed
release manifest. `ReleaseVerifier` verifies the manifest digest, signature,
and referenced evidence bytes. Before that port or any mutation is called,
`require_release_certification_binding` rejects a required missing tuple and any
tuple whose source revision or artifact digest differs from
the signed release.

Production composition should set
`EnvironmentPolicy.require_certification_suite_binding=True`; the reusable
`BaseCdConfig` enables this by default. The policy-model default remains
compatible for callers that construct `EnvironmentPolicy` directly and have not
yet migrated their signed-release format.

## Identity-aware release, promotion, and adoption evidence

The application composition root creates `DeliveryEvidenceContext` from its
identity and observability setup. The context carries opaque journey, release,
promotion, actor/workload, application, and adoption references. CD never sees
the source identifiers or reference-key material.

`EnvelopePromotionRecorder` emits release verification, promotion control, and
state-transition events. It deliberately omits `requested_by`, correlation IDs,
summaries, exception messages, artifact locations, and arbitrary provider
attributes. `promotion_result_evidence` emits a bounded terminal summary, while
`delivery_adoption_evidence` records capability/integration counts and readiness
without embedding the workload manifest.

The consumer AWS adoption keeps CodePipeline as scheduler and approval UI, but
its Deploy action is a CodeBuild-hosted coordinator invocation. The injected
adapter verifies AWS Signer evidence, authorizes the pipeline workload, evaluates
every named AIGP gate, captures the previous CloudFormation template,
executes the approved change set, observes stack/alarms, restores the snapshot
on failure, and publishes the complete JSONL transition/evidence history.

Independent delivery certification remains in the adoption layer. It must join
the signed CI release, deployment plan, terminal promotion result, append-only
history, rollback snapshot, deployment verification, and current-source live
certification matrix. Pipeline success or a locally valid promotion result alone
is not proof that the deployed release was certified.

## Secure defaults

- Release references require manifest and release SHA-256 digests, signer and
  signature references.
- The production profile requires a signed certification tuple for the exact
  AIGP plan, adopter, source, evaluation, and artifact evidence.
- Exact-binding policies require a non-empty CI-approved deployable set and an
  identical candidate-applied set.
- Target policies allow explicit source environments only.
- Rollback-point capture is required by default.
- Required gates fail closed on failed, skipped, malformed or faulting results.
- A fault after a rollback point has been captured attempts rollback, including
  candidate deployment faults that may have partially mutated infrastructure.
- Raw exception messages are not copied into evidence.
- State transitions outside the declared graph are rejected.
- CD never rebuilds, retags or silently substitutes the CI artifact.
- Identity-aware telemetry remains a non-authoritative, fail-open mirror. A
  telemetry fault cannot skip an existing durable recorder or alter promotion.

See [ARCHITECTURE.md](./ARCHITECTURE.md),
[BOUNDARIES.md](./BOUNDARIES.md),
[BEST_PRACTICES.md](./BEST_PRACTICES.md), and
[DESIGN_PRINCIPLES.md](./DESIGN_PRINCIPLES.md).
