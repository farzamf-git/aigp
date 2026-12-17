# Boundaries

## Depends on

- `agentic-contracts` — shared immutable value types.
- `agentic-evaluation` — the `SuiteResult`/`EvaluationRun` model, `run_suite`, the
  per-run `render_junit` reused inside the suite JUnit, and provider-result
  normalizers. This package layers CI concerns on top of it.
- `agentic-config` — the shared configuration model primitive used by
  `BaseCiConfig`; CI remains the owner of CI settings.
- `pydantic` and the Python standard library (`xml.etree`, `pathlib`).
- Optional `integrations/aws` depend on injected/lazy AWS SDK clients and local
  OCI tooling only when an adopter selects the AWS supply-chain adapter.

## Must NOT depend on

- Any application package (`app`, `agentic`, `configs`, `deploy`, `ops`,
  `scripts`, `tools`, `utils`).
- `boto3` / `botocore`, a cloud SDK, or a CI vendor SDK from provider-neutral
  contracts, profiles, execution, gates, evidence, or release policy. AWS SDK
  access is confined to `integrations/aws`; managed evaluation remains owned by
  Evaluation.
- An observability implementation, a CI vendor SDK, or a specific CI system —
  the output is plain files + an exit code that any CI consumes.
- `agentic_harness_delivery.deployment`, `agentic_harness_delivery.cd`,
  infrastructure definitions, signing
  clients, registries, or artifact stores.

A repository boundary test (`tests/unit/test_repository_architecture.py`) enforces
the no-application-imports rule and confirms the package imports from its workspace
location.

Certification metadata remains outside runtime source and may not embed a
CodeBuild project, credential, workload path, or Consumer assertion.

## Owns

- Suite-level CI report rendering (`render_suite_junit` / `render_suite_markdown`
  / `render_suite_json`) — the JUnit `testsuites` aggregation in particular.
- The CI gate: writing report artifacts and mapping a `SuiteResult` to an exit
  code (`write_reports` / `gate_exit_code` / `run_gate`) and the conventional
  artifact filenames.
- Immutable, vendor-neutral CI vocabulary: `CICheck`, `CheckEvidence`,
  `ArtifactEvidence`, `EvaluationEvidence`, `ReleaseGatePolicy`, and
  `ReleaseCandidate`.
- Exact certification-suite policy/evidence binding over a host-supplied AIGP
  plan digest, workload-adoption digest, source fingerprint, and canonical
  evaluation-evidence digest.
- The release-candidate invariant: passing, non-empty evaluation evidence,
  passing evidence for every required check, and at least one content-addressed
  release artifact.
- Portable CI controls, credential-scoped profiles, shell-free command
  execution, explicit child-environment allowlisting, content-free normalized
  profile evidence, vulnerability severity policy, and release-standard
  conformance, including an adopter-supplied approved managed provider and a
  passing `managed-evaluation` check.
- Generic delivery conformance over evidence schema compatibility, evidence
  redaction, dependency direction, and a host-supplied full-adoption manifest.
- Bounded release/adoption evidence containing only classifications, counts,
  outcomes, and purpose-separated safe references.
- `ReleaseEvidenceWorkspace` path confinement and atomic JSON publication below
  one governed release root.
- Exact, owner-attributed and expiring VEX matching over vulnerability ID,
  component name/version/path, source, and owner. Source matching uses the
  scanner-evidenced finding or component source and fails closed when that
  evidence is absent.
- Optional AWS OCI/provenance adapters that consume portable contracts and
  normalize ECR, Inspector, SBOM, and Signer outcomes.
- Validation and aggregation of adopter-selected
  `DeployableImageRequirement` contributions without dropping their owner,
  required build arguments, or generic preparation reference.

## Does NOT own

- Evaluation datasets, evaluators, budgets, per-run execution, suite aggregation,
  asynchronous managed-job lifecycle, or AWS-native result normalizers — those
  are `agentic_harness.governance.evaluation`.
- Managed evaluation clients, privacy projection, request shapes, credentials,
  polling, or result fetching. The host binds provider operations to Evaluation
  and supplies CI an already-normalized result.
- Concrete commands, source paths, suites/bundles, thresholds, and CI pipeline
  resources — those are application/deploy adoption data.
- Which reusable image contributions are selected, application-owned image
  requirements, repository layout, ECR repositories, and preparation hooks.
  The adopter supplies those values.
- Which credential variables are permitted for managed evaluation or release,
  and which managed evaluation providers are approved. The adopter supplies both
  policies; reusable CI only enforces them.
- Source discovery, Consumer capability selection, identity projection,
  reference-key management, telemetry backends, and adoption-manifest
  construction. The host supplies normalized values through public contracts.
- AIGP plan construction, source fingerprinting, and workload-adoption
  hashing. `agentic_harness_testing` and each consuming workload own those values; CI
  compares their supplied digests without importing either package.
- Deployment, promotion, or rollback. Optional AWS CI integrations may perform
  scanner, registry, SBOM, and signing operations for build-time evidence, but
  they do not own deployment or CD decisions.
- The CI system itself. A CodeBuild project, for example, is an AWS adoption of
  this module rather than part of the module.

## Consumed by

- A workload's CI adoption layer, which selects checks and suites, binds managed
  clients, creates content-addressed artifact evidence, publishes reports, and
  stores the resulting release candidate for downstream CD.
