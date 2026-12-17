# Architecture

## Configuration ownership

CI feature settings belong to `agentic_harness_delivery.ci.config` (`BaseCiConfig`). Consumer
specializes and composes that model in `src/example_application/configs/settings.py`; `agentic-config`
remains the shared configuration substrate rather than the owner of CI gates.

```text
 evaluation sources ──> EvaluationRun(s) ──> run_suite ──> SuiteResult
       │                    (agentic_harness.governance.evaluation)                │
       │                                                       ├──> reports + exit code
       │                                                       │    (existing API)
       │                                                       v
       │                                             EvaluationEvidence
       │                                                       │
 other CI checks ──────────────────────────────────> CheckEvidence
 content-addressed build outputs ────────────────> ArtifactEvidence
 exact AIGP plan + workload adoption + source ────> CertificationSuiteEvidence
                                                               │
                                                               v
                                                release-candidate gate
                                                               │
                                          pass ────────────────┴── block
                                           │                       │
                                           v                       v
                                  ReleaseCandidate    ReleaseCandidateBlocked
```

## Where the boundary sits

`agentic_harness.governance.evaluation` owns evaluation: datasets, evaluators, execution, regression
budgets, suite aggregation, asynchronous managed-job lifecycle, and
provider-result normalizers. `agentic_harness_delivery.ci` owns
generic CI evidence, enforceable control/profile models, command execution,
report formats, supply-chain policy, and the decision to emit or block a release
candidate. A workload supplies paths, commands, thresholds, evaluation bundles,
and provider adapters.

The certification manifest records that ownership boundary as local probes and
consumer-owned Evaluation/Observability edges; it contains no CI-vendor job
definition. Optional `integrations/aws` own AWS OCI supply-chain effects behind
portable contracts without changing the provider-neutral release decision.

## Ownership modules

- `contracts/` — frozen check, artifact, evaluation, certification-suite,
  release-policy, and release-candidate schemas. This is the only package that
  defines persisted CI vocabulary.
- `profiles/` — portable controls, credential modes, command declarations, and
  workload profile/result contracts. It declares intent but performs no I/O.
- `execution/` — explicit child-environment construction and shell-free command
  execution. It owns raw subprocess streams, projects only content-free status
  evidence, and can write separate bounded/redacted diagnostic logs.
- `gates/` — authoritative evaluation, vulnerability, exact expiring VEX,
  evidence-schema, redaction, dependency-direction, and adoption decisions.
- `evidence/` — suite report rendering, privacy-safe telemetry envelopes, and
  `ReleaseEvidenceWorkspace`, which confines and atomically writes release
  evidence. Evidence publication cannot alter a gate decision.
- `release/` — release-candidate eligibility and the stricter production
  standard. Approved managed providers are supplied by the adopter.
- `integrations/git/` — optional Git changed-file discovery. Git process details
  do not leak into core contracts.
- `integrations/aws/` — optional provenance, refreshable STS role, and OCI
  lifecycle adapters. They aggregate adopter-selected
  `DeployableImageRequirement` values and may call STS, ECR, Inspector, and
  Signer without changing core gate semantics or making the CI root import an
  AWS SDK.
- `models.py`, `standards.py`, `conformance.py`, `gate.py`, `reports.py`, and
  `changed_files.py` — compatibility façades only. They define no policy or
  implementation.

## The call stack

Four independent host entry points return immutable evidence or an exit code.
`run_profile` normalizes `OSError` and `SubprocessError`; report I/O and
unexpected executor exceptions may propagate, while release/job gates raise
typed exceptions.

```text
run_gate(result, *, output_dir, enforce=True) -> int        # the CI gate boundary
├─ write_reports(result, output_dir)
│  ├─ render_suite_junit(result)   # wraps per-run render_junit into one <testsuites>
│  ├─ render_suite_markdown(result) / render_suite_json(result)
│  └─ write suite.xml / suite.md / suite.json
└─ gate_exit_code(result, enforce)  -> [not enforce] 0 | result.passed ? 0 : 1

run_profile(profile, *, cwd, executor=subprocess_executor, stop_on_failure=True,
            diagnostics_directory=None) -> CIProfileResult
├─ environment = isolated_environment(profile.environment_policy, credential_mode)
│  ├─ credential_mode = check override or profile compatibility default
│  ├─ profile credential mode is a maximum allowed tier
│  ├─ allowlist ordinary process variables
│  ├─ add only adopter-approved credential variables for the selected tier
│  └─ every tier uses a temporary clean HOME and disables undeclared SDK,
│     shared-credential, legacy boto, and instance-metadata discovery
├─ for check in profile.checks:
│  ├─ try: result = executor(check, cwd, environment)        # shell-free
│  │     ├─ optional redacted <check_id>.log outside profile evidence
│  │     └─ CheckEvidence(status + diagnostic filename; never stdout/stderr)
│  ├─ except (OSError, SubprocessError) -> CheckEvidence(status=ERROR)   # never propagates
│  └─ [stop_on_failure and check.required and not passed] -> break
└─ CIProfileResult(
     policy digest + declarations + required checks/controls
     + passed = all required checks passed
   )

produce_release_candidate(*, candidate_id, source_revision, policy, artifacts, checks, evaluation, attributes=()) -> ReleaseCandidate
├─ [evaluation is None or not evaluation.passed] -> reasons        # passing eval is unconditional
├─ [certification policy present] -> require exact suite evidence
│  ├─ exact Harness-plan digest
│  ├─ exact workload-adoption digest
│  ├─ exact source fingerprint
│  └─ canonical digest of this candidate's EvaluationEvidence
├─ for required check in policy.checks: missing / not passed -> reasons
├─ [not artifacts] -> reasons
├─ [reasons] -> raise ReleaseCandidateBlocked(reasons)
└─ return ReleaseCandidate(...)

```

Persisted profile evidence is not accepted by identifier alone. Release
assembly reconstructs the current workload profile and verifies its deterministic
policy digest, ordered declaration, required check set, and required control set
before evaluating the recorded outcomes. Changing a command, timeout,
credential tier, environment policy, required flag, or control invalidates old
evidence.

Long-running AWS operator workflows activate
`integrations.aws.RefreshableAssumedRoleProcess` outside `run_profile`. The
process obtains one bounded STS session, installs botocore refreshable
credentials for SDK calls, and updates only the standard temporary AWS
environment variables after a successful refresh so subsequently launched AWS
CLI processes use the same role. The bootstrap identity, role ARN, tags, and
source identity remain adopter inputs. The helper never serializes credential
material, restores process state that it still owns when closed, and profile
isolation still decides which child checks may receive AWS credentials.

Owner-specific application lifecycles use
`integrations.aws.RefreshableAssumedRoleSession` instead. It returns the same
refreshable explicit boto3 session but never installs environment credentials
or a default boto3 session. This separates in-process client ownership from
subprocess credential propagation and prevents one owner from changing the
credential context of unrelated capabilities.

## Synchronous managed-result path

Some managed providers return evaluation metrics synchronously. The workload
invokes that provider and applies its privacy projection outside `agentic_harness_delivery.ci`,
then uses `agentic_harness.governance.evaluation` to normalize the metrics into an `EvaluationRun`.
The resulting `SuiteResult` enters the same report and release gates as every
other run. No provider client, request payload, or response shape enters the CI
package.

## Async job lifecycle

Some managed evaluations are asynchronous. `agentic_harness.governance.evaluation` owns the
driver, which models exactly three host-supplied steps:

1. `launch()` → a job id.
2. `poll(job_id)` → the raw job response.
3. `status_of(response)` → a status string, compared case-insensitively against
   the success/failure state sets.

On success, the adopter fetches and normalizes scores through Evaluation,
producing an `EvaluationRun` that joins the CI suite. CI never owns or executes
the polling lifecycle.

## Release-candidate invariant

`produce_release_candidate` enforces five invariants:

1. Evaluation evidence exists.
2. The evaluation contains at least one run and one evaluation and is fully
   passing.
3. Every check marked required by `ReleaseGatePolicy` has passing evidence.
4. At least one digest-addressed release artifact exists.
5. When `ReleaseGatePolicy.certification_suite` is declared, the candidate
   contains evidence matching the exact AIGP plan, workload adoption,
   source, and evaluation digests.

Optional failures may be retained as advisory evidence, but they cannot stand in
for required checks. Duplicate check evidence is rejected.

## Certification-suite binding

```text
agentic_harness_testing plan digest --------\
consumer adoption-manifest digest ---+--> CertificationSuitePolicy
source fingerprint ------------------+             │ exact comparison
EvaluationEvidence canonical digest -/             v
                                          CertificationSuiteEvidence
                                                     │
                                                     v
                                             ReleaseCandidate
                                                     │
                                                     v
                                      adopter signs candidate manifest
```

The producer of each value remains its owner. CI receives only normalized
SHA-256 digests and `EvaluationEvidence`; it imports neither `agentic_harness_testing`
nor the consuming application. Because both the policy and proof are serialized
inside `ReleaseCandidate`, the existing detached candidate signature covers the
complete certification binding.

## Delivery conformance plane

```text
host source scan ----------> DependencySnapshot ----\
host adoption manifest ---> generic mapping ---------+--> CI CheckEvidence
cross-Harness evidence ----> EvidenceEnvelope -------/

ReleaseCandidate + SafeReference[] --------------------> release envelope
Adoption gate + SafeReference[] -----------------------> adoption envelope
```

The host owns discovery and composition. CI owns deterministic validation and
bounded results. It does not read application modules, resolve identities, or
configure an observability provider.

## Image-contribution and AWS adoption pattern

The application declares a `CIProfile` containing its concrete commands, paths,
test slices, output locations, and explicit credential-variable allowlists.
Local development and CodeBuild invoke the same profile runner.

```text
AIGP capability ─────> DeployableImageRequirement ──┐
AIGP capability ─────> DeployableImageRequirement ──┼─> adopter aggregation
Application image ───> DeployableImageRequirement ──┘          │
                                                               v
                                              image_specs_from_requirements
                                                               │
                                      optional integrations/aws OCI lifecycle
                                                               │
                         ReleaseEvidenceWorkspace <── immutable evidence
```

The adopter decides which capability contributions form its product and adds
application-owned images. Aggregation fails on conflicting image ownership,
Dockerfiles outside the repository, missing Dockerfiles, or missing mandatory
provenance build arguments. `RuntimeImageSpec` retains the contributing owner,
ordered required arguments, platform, and optional generic preparation
reference. The AWS build command is derived from that retained declaration; it
does not replace it with a fixed argument list. Image evidence repeats the owner
and required arguments so later controls can audit the composition. The AWS
adapter owns AWS Inspector and Signer calls, but its normalized results must
still satisfy `VulnerabilityPolicy` and `ReleaseStandard` before a
`ReleaseCandidate` can be consumed by CD.

For OCI adoption, the workload supplies the full source revision and an opaque
execution reference to each build, assigns a candidate tag unique to that
execution, verifies the corresponding image labels, and records digest-pinned
external image inputs. Registry publication resolves the authoritative image
digest; scanning, signing, release evidence, and CD bind to that digest rather
than the diagnostic tag. A retry creates a new execution-bound tag instead of
reusing an earlier tagged image.

The generic release gate requires passing evaluation. The stricter
`ReleaseStandard` additionally requires a passing `managed-evaluation` check and
an adopter-supplied approved managed provider. The reusable package has no
built-in provider names.

## Determinism and testability

Every external effect is injected: the Evaluation job callables, polling
`sleep`, process executor, source environment, and report output directory.
There is no AWS SDK, network, or wall-clock dependency in the provider-neutral
release gate. AWS effects exist only in the optional adapter and accept injected
clients/runners. `ReleaseEvidenceWorkspace` rejects root targeting and path
escape, and replaces JSON files atomically. Evidence uses tuples rather than
mutable collections, and every public value object is frozen and rejects
unknown fields.
