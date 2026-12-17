# Boundaries

## Depends on

- `agentic-contracts` for the immutable schema convention.
- `agentic-deployment` as the supported lower-level deployment mechanism
  dependency. Concrete use is behind `CandidateDeploymentPort`.
- Python standard library and Pydantic through `agentic-contracts`.

## Must not depend on

- `boto3`, `botocore`, AWS clients or global AWS sessions.
- Application packages, domain schemas, resource names or environment values.
- Consumer or any other workload-specific code.
- Concrete identity, evaluation, FinOps, health, registry, gateway, routing,
  prompt, policy or guardrail implementations.

Those capabilities integrate through `PromotionAuthorizer`,
`PromotionGateEvaluator`, `CandidateObserver`, and `PromotionRecorder`.

## Owns

- Environment promotion policy contracts.
- Signed immutable release references consumed from CI.
- The provider-neutral certification-suite tuple binding AIGP, adopter,
  source, evaluation, and artifact digests.
- Provider-neutral immutable deployable declarations and exact
  approved-versus-applied binding policy.
- Promotion gate phases and ordered execution.
- Candidate/rollback/evidence contracts.
- The allowed state-transition graph.
- The decision to finalize, fail, roll back, or report rollback failure.
- Safe normalization of external faults.
- Provider-neutral release, promotion, transition, terminal-result, and
  adoption evidence over purpose-separated safe references.
- The immutable verification contract resolved from `FULL` or
  `RELEASE_POINTER`, including the exact required/permitted claims and the
  prohibition on using release-pointer evidence to claim workload alarms or
  exact applied-artifact binding.
- The detached-signature integration contract, pinned command adapter, and
  `tools/detached-signature-verifier` implementation used to verify AWS Signer
  Notation envelopes.

## Does not own

- Source checkout, build, unit tests, evaluation execution, SBOM generation,
  artifact signing or release publication. CI owns those.
- AIGP/adopter certification execution, evidence persistence, and evidence
  retrieval. Testing and application adapters own those; the release-verifier
  adapter verifies their declared bytes.
- CloudFormation, ECR, CodeBuild, AgentCore Runtime, Gateway or other AWS API
  mechanics. `agentic-deployment` and application adapters own those.
- AWS signing-job creation, signing-profile lifecycle, artifact publication, or
  credential acquisition. CD verifies supplied detached signatures; CI and the
  provider adoption own signature production and storage.
- Identity or Cedar decisions; CD consumes their authorization outcome.
- Health, evaluation, FinOps, contracts, registry or policy algorithms; CD
  consumes their gate evidence.
- Pipeline persistence, scheduling, approvals UI or credentials. AWS-native
  orchestration adapters own those concerns.
- Joining CI release, deployment-plan, promotion-history, rollback,
  deployment-verification, and live-certification artifacts into an
  environment-specific delivery certificate. The workload adoption layer owns
  that independent check.
- Workload rollout topology and component names.
- Raw user/workload identifiers, reference-key management, journey creation,
  identity projection, telemetry exporters, and application adoption manifests.
  The composition root supplies only opaque references and bounded status.

## Internal ownership boundaries

- `contracts/` owns data shape only; it does not make promotion decisions.
- `policy/` owns pure validation and transition rules; it does not call ports.
- `orchestration/` owns ordering and rollback decisions; it does not implement
  provider operations.
- `integrations/` owns behavioral ports and narrowly scoped CD integrations.
  Detached-signature verification is the explicit exception because
  cryptographic release verification belongs to CD; deployment adapters remain
  consumer-owned.
- `evidence/` owns bounded projection, not authoritative promotion state.
- `profiles/` owns reusable defaults, not application environment values.
- `profiles/` also owns scope resolution. Applications may select a reusable
  scope but must not create their own scope-to-claim mapping.
- `compatibility/` re-exports symbols and must contain no implementation logic.

An application adapter may map an OCI digest, archive version, template hash, or
another provider-specific immutable object into `DeployableArtifact`; the
AIGP contract does not prescribe the provider.

## Dependency rule

Applications point into `agentic-cd`; `agentic-cd` never points back into an
application. Other reusable capabilities are composed beside CD through
protocols, not imported into the state-machine core.

Certification edges and `CertificationSuiteBinding` describe public evidence
dependencies as data; they do not permit `agentic-cd` runtime source to import
Testing, Consumer, or peer implementations.
