# Agentic CI

Reusable, vendor-neutral CI quality gates for agent systems. `agentic_harness_delivery.ci` turns
completed evaluation runs and other workload checks into immutable evidence. It
can emit evaluation reports and can produce a content-addressed release candidate
only after evaluation and every required check pass.

> **Target (plan BLD-1, BLD-2, CTL-3):** CI runs in Build from the Control CI/CD baseline (gates, evaluations, security checks, IAM analysis, package and sign); spokes add or tighten checks, never remove them. See [platform planes](../../../docs/platform-planes.html) and the [implementation plan](../../../docs/ROADMAP.md).

Managed evaluations, including their asynchronous launch and polling lifecycle,
are completed and normalized by `agentic-evaluation` before they reach this
package. The provider-neutral core has no cloud or CI vendor SDK and is fully
testable with fakes. Optional adapters under `integrations/aws` implement the
AWS OCI supply-chain lifecycle without moving AWS behavior into the core gates.

## What it does

- Runs reusable lint, architecture, contract, test, security, and evaluation
  gates for agentic releases.
- Converts checks and managed evaluation results into immutable, privacy-safe
  release evidence and reports.
- Binds the exact AIGP certification plan, workload adoption manifest,
  source fingerprint, and normalized evaluation evidence into the release
  candidate that downstream signing protects.
- Produces a content-addressed release candidate only after every required gate
  and supply-chain standard passes.
- Confines release artifacts to a `ReleaseEvidenceWorkspace` and writes JSON
  evidence atomically below its declared release root.
- Applies vulnerability exceptions only when vulnerability ID, component name,
  version, discovered component path, source, owner, and unexpired lifecycle
  all match the declared VEX entry.
- Aggregates reusable `DeployableImageRequirement` contributions from selected
  AIGP packages into adopter-owned image builds.

## Certification

`certification/manifest.json` registers deterministic profile, supply-chain,
Evaluation-evidence, and privacy-safe release-evidence proofs. It certifies the
reusable CI policy locally; provider-specific CodeBuild execution is an
adoption probe over the same release contracts.

## Generic CI worker (plan BLD-2)

`GenericCertifier` is Build's CI for any use case, agent or MCP server
candidate. It takes the resolved `CiCdBaseline` (hub steps plus the spoke's
added or tightened ones) and Control's mandatory evaluation set. A Builder can
add evaluations but cannot remove Control's. It refuses with `EVIDENCE_MISSING`
when a baseline step or a required evaluation did not run (and when no
evaluation ran at all), and with `EVIDENCE_FAILED` when one did not pass. Only
then does it build the candidate with the real results and sign its canonical
digest through an injected `CandidateSigner` (KMS `Sign` in AWS). The local
Console runs no evaluations, so it never records a synthetic pass: a system
with a required evaluation fails its local CI run with `EVIDENCE_MISSING`.

The Build CI pipeline is AWS CodePipeline (CodeBuild as the runner) with a
manual approval stage before Submit to Control.

## Configuration ownership

`agentic_harness_delivery.ci.config` owns the reusable `BaseCiConfig` settings. Consumer
subclasses and composes them in `src/example_application/configs/settings.py`; `agentic-config`
provides shared loading and model primitives, not CI policy.

## What it provides

- `run_gate(suite_result, output_dir=, enforce=)` — write the suite reports and
  return the CI exit code in one call.
- `write_reports` / `gate_exit_code` — the two halves separately.
- `render_suite_junit` / `render_suite_markdown` / `render_suite_json` —
  suite-level reports (one JUnit `testsuites` root wrapping one `testsuite` per
  run) that a CI system ingests as a single test report.
- Managed-job lifecycle APIs are owned exclusively by
  `agentic_harness.governance.evaluation`; CI consumes their terminal evidence
  without re-exporting the provider lifecycle.
- `CICheck`, `CheckEvidence`, `ArtifactEvidence`, and `EvaluationEvidence` —
  frozen, strict, provider-neutral evidence vocabulary.
- `ReleaseGatePolicy` — workload-supplied required and advisory checks.
- `CertificationSuitePolicy` / `CertificationSuiteEvidence` — expected and
  proven SHA-256 bindings for the reusable platform plan, workload adoption
  manifest, source tree, and normalized evaluation evidence.
- `certify_suite` — fail closed on any certification-input drift and produce the
  immutable evidence embedded in the release candidate.
- `evaluation_evidence_from_suite` — normalize a non-empty `SuiteResult` into
  immutable evaluation evidence.
- `produce_release_candidate` — emit a `ReleaseCandidate` only when evaluation
  passed, all required checks passed, and at least one content-addressed release
  artifact is present. Otherwise it raises `ReleaseCandidateBlocked`.
- `CIProfile` / `CommandCheck` / `run_profile` — one enforceable local and CI
  execution path for lint, formatting, configuration, architecture,
  generated-artifact, contract, test, and evaluation controls.
- `CredentialEnvironmentPolicy` — explicit process and credential-variable
  allowlists for hermetic, managed-evaluation, and release tiers. Every tier
  receives a temporary clean home and disables undeclared shared SDK config,
  shared credentials, legacy boto config, and instance-metadata discovery.
- `integrations.aws.RefreshableAssumedRoleProcess` — optional AWS adapter for
  one long-running STS role boundary used by delivery and certification
  operators. SDK clients receive botocore refreshable credentials, while
  successful refreshes update only the standard AWS variables inherited by
  later child processes. Closing the owner restores the previous environment
  and default SDK session when they are still owned by that helper.
- `integrations.aws.RefreshableAssumedRoleSession` — the scoped counterpart for
  application and owner-lifecycle code that needs refreshable SDK clients but
  must not change process credentials or boto3's default session. Credentials
  never enter evidence, and importing the provider-neutral CI root does not
  load an AWS SDK.
- `VulnerabilityPolicy` / `ReleaseStandard` — provider-neutral enforcement over
  scanner, SBOM, signing, provenance, and managed-evaluation evidence.
  `ReleaseStandard` requires the adopter to supply its approved provider set; an
  omitted or unapproved provider blocks release.
- `VulnerabilityException` / `apply_vulnerability_exceptions` — exact,
  owner-attributed, expiring VEX matching. The declared source must be present
  in the finding or affected component's scanner evidence; merely recording a
  source in the exception is never sufficient.
- `ArtifactSourceAttestation` / `bind_artifact_source_attestations` — bind a
  source verified by an image-preparation step to exact scanner-reported paths.
  The AWS OCI adapter carries typed `ImagePreparationEvidence` into the scanner,
  preserving provenance for copied layers without weakening VEX matching.
- `ReleaseEvidenceWorkspace` — path-confined directories and atomic JSON writes
  for one governed release.
- `image_specs_from_requirements` — adopter-side aggregation and validation of
  reusable `DeployableImageRequirement` contributions, including unique image
  ownership, repository-confined Dockerfiles, platform, and required build
  arguments.
- `agentic_harness_delivery.ci.integrations.aws` — optional AWS provenance and OCI adapters for
  ECR publication, Inspector/ECR scan evidence, SBOMs, and AWS Signer-backed
  signing. These adapters consume portable CI contracts; they do not define
  release policy.
- OCI provenance requirements that let an adopter prove the full source
  revision, unique execution-bound build reference, digest-pinned external
  images, SBOM, scan result, signature, and authoritative registry digest
  without making container tooling part of the reusable package.
- Delivery conformance gates for evidence schema compatibility, privacy
  redaction, dependency direction, and complete workload adoption.
- Privacy-safe release/adoption envelopes containing only bounded
  classifications and purpose-separated `SafeReference` values.

```python
from agentic_harness_delivery.ci import (
    ArtifactEvidence,
    CertificationSuitePolicy,
    CheckEvidence,
    CheckStatus,
    CICheck,
    ReleaseGatePolicy,
    certify_suite,
    evaluation_evidence_digest,
    evaluation_evidence_from_suite,
    produce_release_candidate,
    run_gate,
)

# Existing reporting API remains available.
run_gate(suite, output_dir="build/evaluation")

evaluation = evaluation_evidence_from_suite(suite)
suite_policy = CertificationSuitePolicy(
    harness_plan_digest="b" * 64,
    workload_adoption_digest="c" * 64,
    source_fingerprint="d" * 64,
    evaluation_evidence_digest=evaluation_evidence_digest(evaluation),
)
suite_evidence = certify_suite(
    policy=suite_policy,
    harness_plan_digest="b" * 64,
    workload_adoption_digest="c" * 64,
    source_fingerprint="d" * 64,
    evaluation=evaluation,
)
policy = ReleaseGatePolicy(
    policy_id="workload-release@v1",
    checks=(CICheck(check_id="tests", description="Focused tests"),),
    certification_suite=suite_policy,
)
candidate = produce_release_candidate(
    candidate_id="candidate-42",
    source_revision="git-sha",
    policy=policy,
    artifacts=(
        ArtifactEvidence(
            artifact_id="application",
            kind="container-image",
            digest="a" * 64,
        ),
    ),
    checks=(
        CheckEvidence(
            check_id="tests",
            status=CheckStatus.PASSED,
            summary="Focused tests passed",
        ),
    ),
    evaluation=evaluation,
    certification_suite=suite_evidence,
)
```

## Ownership map

```text
agentic_harness_delivery.ci/
├── contracts/        immutable checks, certification and release vocabulary
├── profiles/         controls, credential modes, workload profile declarations
├── execution/        environment isolation and shell-free process runner
├── gates/            evaluation, vulnerability, adoption, privacy and boundaries
├── evidence/         reports, safe projections and confined release workspace
├── release/          candidate eligibility and adopter-supplied release standard
├── integrations/git/ changed-file source discovery
├── integrations/aws/ optional AWS OCI and provenance adapters
├── config.py         reusable CI configuration contract
└── jobs.py           existing Evaluation compatibility facade
```

The top-level API remains stable:

```python
from agentic_harness_delivery.ci import CIProfile, ReleaseStandard, run_profile
```

Legacy module imports such as `agentic_harness_delivery.ci.models`, `agentic_harness_delivery.ci.standards`, and
`agentic_harness_delivery.ci.changed_files` are compatibility re-exports. New code should import
from the ownership package when it needs a narrower boundary.

## Credential-safe execution

Profiles do not inherit `os.environ`. The runner constructs a child environment
from `CredentialEnvironmentPolicy`:

- Every `CommandCheck` declares its own credential mode. The profile mode is
  only a ceiling and a compatibility default, so lint, formatting, contracts,
  and tests stay credential-free even inside a release profile.
- Every mode receives a temporary clean home and explicitly disables implicit
  shared AWS config, shared credentials, legacy boto config, and EC2 metadata
  discovery.
- `NONE` receives ordinary allowlisted process variables only.
- `MANAGED_EVALUATION` adds only variables named by
  `managed_evaluation_environment`.
- `RELEASE` adds only the managed-evaluation and release variables explicitly
  named by the adopter. AWS CodeBuild container credentials remain supported
  only when their exact container credential variables are allowlisted.

Raw stdout and stderr never enter `CIProfileResult`. Adopters can supply a
diagnostics directory to write per-check, bounded, permission-restricted logs
with explicit credential values and common token/PII forms redacted. Persisted
profile evidence contains only control, return code, credential mode, a bounded
status summary, and the diagnostic filename.

`CIProfileResult` also binds the complete policy digest, ordered check
declaration, required check set, and required control set. A release consumer
must call `require_profile()` (or load with `expected_profile=`) so evidence
from an older or weaker profile cannot authorize the current release.

## Dependency rule

The provider-neutral core depends only on `pydantic`, `agentic-config`,
`agentic-contracts`, and `agentic-evaluation`. It must not import application
code, deployment logic, an observability implementation, or a cloud/CI vendor
SDK. Optional `integrations/aws` modules may use lazy, injected AWS clients for
the supply-chain operations they own. Core contracts, profiles, gates, release
decisions, and evidence models remain importable and testable without those
adapters.

The host also supplies AIGP plan digest and workload-adoption digest as
plain values. `agentic_harness_delivery.ci` deliberately does not import
`agentic_harness_testing` or a
consumer such as Consumer to discover them.

## OCI adoption contract

Each independently deployable AIGP capability may contribute a portable
`DeployableImageRequirement`. The consuming application selects and aggregates
those contributions, adds its own application images, and supplies the
repository root and any preparation hooks. This keeps image ownership with the
capability while keeping product composition with the adopter.

The provider-neutral core does not build containers, assign registry tags, or
call a registry. The optional AWS adapter may perform those operations after
validating the aggregated requirements. Every adopter and provider adapter must
satisfy the same portable evidence contract:

1. Every aggregated build spec retains the contributing capability owner and
   its ordered `required_build_arguments`; the adapter supplies exactly those
   declared arguments and fails closed when a value is unavailable.
2. Every build receives the full source revision, an opaque build-execution
   reference, and a candidate tag unique to that execution.
3. External base and tool images are pinned by platform-specific digest and
   recorded as build inputs.
4. The built image labels are checked against the expected source revision and
   build reference before publication.
5. Publication resolves the registry digest. The descriptor, SBOM, scanner
   result, signature, and release candidate all bind to that digest.
6. CD consumes the approved digest URI. The candidate tag remains diagnostic
   and is never the deployment or promotion authority.

A retry is a separate build execution and therefore receives a new candidate
tag. It must not reuse an image merely because an earlier execution published a
matching tag.

### Private package installation during OCI builds

Adopters may install private packages without turning a short-lived credential
into a Docker build argument, image layer, provenance record, or AIGP
evidence field. Pass a mapping of provider-neutral BuildKit secret IDs to host
environment-variable names:

```python
manifest = build_release_images(
    # Existing release arguments omitted.
    build_argument_values={
        # The repository endpoint is configuration, not a credential.
        "CODEARTIFACT_PYPI_URL": codeartifact_endpoint,
    },
    build_secret_env={
        "private_package_token": "CODEARTIFACT_AUTH_TOKEN",
    },
)
```

The AWS adapter emits only
`--secret id=private_package_token,env=CODEARTIFACT_AUTH_TOKEN`. It validates
that the named environment variable exists, but does not read or serialize its
value. The caller remains responsible for obtaining the short-lived
CodeArtifact token with its delivery identity and placing it in the build
process environment.

The Dockerfile must consume the secret as a BuildKit mount:

```dockerfile
# syntax=docker/dockerfile:1
ARG CODEARTIFACT_PYPI_URL
RUN --mount=type=secret,id=private_package_token \
    export UV_INDEX_AIGP_CODEARTIFACT_USERNAME=aws && \
    export UV_INDEX_AIGP_CODEARTIFACT_PASSWORD="$(cat /run/secrets/private_package_token)" && \
    uv sync --frozen --no-dev \
      --index "aigp-codeartifact=${CODEARTIFACT_PYPI_URL}/simple/"
```

Do not echo the mounted value, embed it in a URL, copy `/run/secrets`, or reuse
the environment-variable name as an `ARG`. BuildKit removes the mount after the
`RUN` instruction, and AIGP rejects a secret environment-variable name
that is also declared as a build argument.

## Identity-aware delivery conformance

`evidence_schema_gate` and `evidence_redaction_gate` validate generic
cross-capability envelopes before release. `dependency_direction_gate` consumes a
host-generated import snapshot, and `full_adoption_gate` checks a host-supplied
`agentic.harness.adoption@v2` manifest. A Consumer profile can therefore require
every selected AIGP capability and integration without reusable CI importing
Consumer or Core.

Consumer derives this evidence from its real full platform manifest and the
completed release JUnit report. A missing, empty, failed, or errored test report
cannot be rewritten into a tested adoption claim. Its release profile executes
dependency direction, full adoption, evidence schema, and evidence redaction as
required controls rather than merely advertising them in profile metadata.

`release_candidate_evidence` and `adoption_gate_evidence` omit raw revisions,
candidate IDs, principals, prompts, payloads, and provider responses. The host
composition root supplies keyed, purpose-separated references. Telemetry
publication is fail-open and cannot change release eligibility.

See [ARCHITECTURE.md](ARCHITECTURE.md), [DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and [BEST_PRACTICES.md](BEST_PRACTICES.md).
