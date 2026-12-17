# Best Practices

## Treat evaluation as an unconditional release gate

Reporting and release eligibility are intentionally different. `run_gate` keeps
its existing advisory `enforce=False` option, but `produce_release_candidate`
always requires passing `EvaluationEvidence`. A policy cannot turn evaluation
off, and an empty suite cannot be represented as trustworthy evaluation evidence.

Run the reusable certification manifest in the same credential-free tier as
architecture and contract checks so a missing delivery edge blocks before
managed evaluation or release credentials are introduced.

## Tier evaluation by credentials, not by "offline vs online"

Split the gate by what it *needs*: a hermetic tier (deterministic bundles, no AWS
credentials) for fast pull-request feedback, and a credentialed tier that adds
synchronous managed calls or asynchronous Bedrock/AgentCore jobs on a CI project
whose role can call those services. Dataset provenance and privacy rules apply to
both tiers; “synchronous” does not mean “safe to upload arbitrary runtime
content.” Run either tier on demand from scripts.

## Keep provider execution inside Evaluation

Bind managed-provider clients to `agentic_harness.governance.evaluation` in the host composition
root. For synchronous and asynchronous providers alike, privacy-project,
execute, poll when needed, fetch, and normalize before passing the resulting
`SuiteResult` into CI. Never put credentials, client objects, request content,
or vendor response shapes in CI evidence.

```python
run = evaluation_run_from_bedrock_job(
    host_fetches_scores(result), job_name="quality", budget=budget
)
```

## Let Evaluation own a realistic polling budget

`max_attempts × poll_interval_s` must exceed the job's worst-case runtime, or the
Evaluation run fails with `JobTimeout`. Model-evaluation jobs can take many
minutes; configure the Evaluation runner with headroom and a modest polling
interval to avoid throttling the control plane. CI should only consume the
final normalized evidence.

## Publish reports and preserve their digests

Let CI gate on the process exit code (`run_gate` returns it), and point the CI
system's test-report ingestion at `suite.xml` so you get per-run, per-case
pass/fail history in the CI UI. Keep `suite.md` as a build artifact for humans.
Add report files to `EvaluationEvidence.artifacts` using their immutable digests
so downstream delivery can verify the exact evidence it received.

## Every run should carry a budget

A run without a `budget_check` only contributes a soft "no failures" signal to the
suite gate. For anything you actually want to block a build, give the run a
`RegressionBudget` (absolute minimums, and baseline-relative limits where you have
a known-good baseline) so the gate decision is explicit.

## Use `enforce=False` only for report-only stages

A pre-merge advisory stage can produce reports without failing the build
(`enforce=False`), but the merge/main gate should enforce. Don't leave enforcement
off on the gate that protects the branch.

## Treat a managed-provider failure as a gate failure, not a warning

`JobFailed`, `JobTimeout`, or failure to obtain a valid synchronous managed result
mean the evaluation did not produce trustworthy evidence. Let them fail the CI
phase rather than catching and passing — a gate that green-lights on an un-run
evaluation defeats the purpose.

## Make release artifacts content-addressed

Use immutable digests for images, packages, manifests, SBOMs, and reports. A tag,
branch, mutable URL, or filename alone is not release evidence. `ArtifactEvidence`
requires a digest and `produce_release_candidate` requires at least one release
artifact.

## Confine release evidence to one workspace

Create one `ReleaseEvidenceWorkspace` per release execution and place reports,
SBOMs, scan evidence, signatures, provenance, and image descriptors beneath it.
Use its path helpers and atomic JSON writer instead of joining untrusted path
fragments or writing directly into a shared build directory. A path escape or
attempt to target the workspace root must fail before any write.

## Require exact, owned, expiring VEX entries

A vulnerability exception is not a vulnerability-ID allowlist. Match the exact
vulnerability ID, component name, component version, scanner-discovered
component path, declared source, and accountable owner. Reject expired entries
for the whole run rather than silently ignoring them. Preserve the applied
owner, source, path, and expiry in bounded evidence so reviewers can identify
the accountable exception without retaining the full scanner payload.
Require the exact source to be independently present in the scanner finding or
affected component properties. Never treat the source written in the exception
manifest as proof of the artifact that was scanned.

## Bind the complete certification suite before signing

Construct `CertificationSuitePolicy` from the exact AIGP plan selected for
the build, the consuming workload's canonical adoption-manifest digest, the
source fingerprint, and `evaluation_evidence_digest(evaluation)`. Then call
`certify_suite` with the independently observed values and pass the resulting
evidence to `produce_release_candidate`.

Any changed plan, adoption manifest, source tree, or evaluation result must
produce a new candidate. Do not let CI rediscover these inputs by importing
`agentic_harness_testing` or application code: their owners publish normalized digests,
and CI performs the exact comparison. Sign the serialized release candidate
only after this gate, ensuring the detached release signature protects both the
expectation and the proof.

## Bind OCI builds to source and one execution

Require every container build to receive the full source revision, an opaque
build-execution reference, and a candidate tag unique to that execution. Verify
the expected revision and build reference from the built image labels before
publication. Record the Dockerfile, lockfile, target platform, and every
digest-pinned external base or tool image as provenance inputs.

Do not use an existing registry tag as a successful retry. A retry is a new
execution with a new candidate tag and new evidence. Once the image is pushed,
resolve its registry digest and make that digest the authoritative identifier
for SBOM generation, vulnerability findings, signing, release evidence, and CD.
The tag is useful for diagnostics and lifecycle management only.

Let each reusable capability publish a `DeployableImageRequirement` for images
it owns. The consuming application aggregates only its selected capabilities,
adds application-owned requirements, and validates them with
`image_specs_from_requirements`. Do not copy AIGP Dockerfile metadata into a
second application list. Preserve owner, ordered required build arguments, and
the generic preparation reference in the executable image spec and emitted
evidence. Generate `--build-arg` flags from that declaration and fail closed
when a required value is missing; do not silently fall back to a fixed common
argument set. Conflicting image names, repository path escapes,
missing Dockerfiles, or missing `GIT_SHA`, `IMAGE_TAG`, and `BUILD_REF`
arguments must block before a build starts.

Keep policy portable even when using `agentic_harness_delivery.ci.integrations.aws`. The AWS
adapter owns ECR, Inspector, SBOM, and Signer mechanics; the core still decides
whether normalized evidence satisfies the release standard.

### Mount private-package credentials as BuildKit secrets

Keep a private package repository endpoint in an ordinary build argument, but
pass its short-lived credential through `build_secret_env`. The mapping is from
a provider-neutral BuildKit secret ID to an environment-variable name; only
those names appear in the Docker command. The credential value stays in the
build process environment and BuildKit's ephemeral `/run/secrets/<id>` mount.

For AWS CodeArtifact, obtain the authorization token immediately before the
build with the workload's scoped delivery role. Do not put the token in an
`ARG`, Dockerfile, package-index URL, source file, lockfile, image label,
provenance document, or release evidence. Do not print the token from a
Dockerfile command. Keep the adapter generic: CodeArtifact owns token issuance,
while the OCI adapter owns only value-free BuildKit secret transport.

## Declare required checks in policy

Put required/advisory status in `ReleaseGatePolicy`, not in pipeline control flow.
A required check that is missing, failed, errored, or skipped blocks release.
Optional failed evidence remains attached to the candidate for audit and must not
be silently discarded.

## Adopt one reusable profile locally and in CI

Define workload commands as `CommandCheck` values grouped into a versioned
`CIProfile`. Use the same profile runner from a developer shell and the CI
provider rather than maintaining a second, drifting buildspec implementation.
PR profiles should declare `CredentialMode.NONE`; release profiles may declare
only the credentials required for managed evaluation, scanning, and signing.
Treat the profile mode as a ceiling. Assign `CredentialMode.NONE` to ordinary
checks, `MANAGED_EVALUATION` only to provider evaluation, and `RELEASE` only to
provenance, scanning, publication, and signing operations.

The reusable package defines the controls and evidence format. The workload owns
the concrete commands, paths, test selection, and evaluation datasets.

## Allowlist child-process environments

Do not treat `CredentialMode` as a label. Define a
`CredentialEnvironmentPolicy` and name every variable allowed into a
credentialed subprocess. The default policy forwards no credentials. Every
mode uses a temporary clean home and blocks undeclared shared AWS
config/credential files, legacy boto configuration, and EC2 metadata
discovery, so a developer's shell or CI host cannot silently add another
credential source. Credentialed modes should allowlist CodeBuild's short-lived
container credential variables (or another explicit workload-identity source),
never a developer home directory.

Keep `process_environment` limited to execution necessities such as `PATH`,
locale, temporary directory, and the selected virtual environment. Add
provider-specific credential variables only in the workload profile. Never pass
the complete parent environment.

In AWS CodeBuild, prefer the project's short-lived service-role credentials.
Store other sensitive values in Systems Manager Parameter Store or Secrets
Manager and reference them from the build configuration; do not hard-code
access keys or passwords as plaintext project environment variables.

For an operator that must assume a role across a validation lasting longer than
one STS session, use
`agentic_harness_delivery.ci.integrations.aws.RefreshableAssumedRoleProcess`.
Do not copy one `AssumeRole` response into a process-wide static boto3 session.
Keeping this adapter under the AWS integration boundary preserves a
provider-neutral CI import. The adapter refreshes SDK credentials before expiry
and keeps subsequently launched AWS subprocesses aligned with the same role
without persisting credentials. Close it at the end of the operator scope so it
can restore the environment and default boto3 session it replaced.

If no child process needs the assumed credentials, use
`agentic_harness_delivery.ci.integrations.aws.RefreshableAssumedRoleSession`.
Pass its explicit session to owner-local clients and persistence adapters. Do
not install an application lifecycle's credentials into `os.environ` or
`boto3.DEFAULT_SESSION`; unrelated capabilities in the same process must retain
their own credential boundary.

## Bind evidence to the exact profile policy

Do not accept a passing profile identifier as sufficient release evidence.
Persist the deterministic profile digest, ordered check declaration, required
check set, and required control set. The release consumer must compare all four
with the current profile before trusting any outcomes. This prevents stale
evidence from surviving a strengthened command, timeout, environment policy,
credential tier, required flag, or control set.

## Keep command output out of release evidence

Stdout and stderr can contain customer fixtures, prompts, tokens, signed URLs,
provider responses, or secrets printed by a failing tool. `CIProfileResult`
contains only a bounded status summary, control identifier, return code,
credential mode, and optional diagnostic filename. For actionable failures,
configure a separate diagnostics directory: the runner writes bounded,
owner-readable logs after removing explicitly allowlisted credential values and
common token, access-key, and email forms. Treat those logs as operational
artifacts with short retention; they are not release evidence.

## Make the release profile own every gate

Do not bolt SBOM generation, vulnerability scanning, provenance verification,
or signing onto a buildspec after the profile has passed. Represent each as a
required profile control with a shell-free command. The provider buildspec
should invoke the profile once, then pass the profile result and generated
artifacts to release assembly. This keeps local and managed execution on the
same policy path and prevents a direct profile run from bypassing the
supply-chain gates.

## Treat generated protocols as release inputs

Regenerate OpenAPI, MCP/tool, and structured-output catalogs deterministically.
CI must compare them with the committed artifacts and run compatibility checks
against the last released baseline. Include the resulting contract catalog as a
content-addressed release artifact so CD can prove what was approved.

## Normalize scanner and signer evidence

AWS-native adapters may call Amazon Inspector and AWS Signer, but provider
responses should be reduced to `VulnerabilityPolicy`, `ArtifactEvidence`, and
passing release checks before entering the portable release candidate. Never
make a scanner's proprietary payload the release contract.

Managed evaluation provider approval follows the same rule. Construct
`ReleaseStandard(approved_evaluation_providers=...)` in the adopter. The
reusable default approves no provider and therefore fails closed.

## Keep evidence bounded and content-free

Use `EvidenceAttribute` for short identifiers such as tool versions or report
references. Do not store credentials, raw prompts, customer content, test
fixtures, logs, or provider payloads in the release candidate. Store large
evidence externally and reference it with `ArtifactEvidence`.

## Gate identity-aware evidence before release

Run schema compatibility and redaction gates over every cross-capability envelope.
Treat an empty evidence set, incompatible schema, raw reference algorithm,
credential/PII-like value, prompt, payload, or document field as a failed gate.
Only publish keyed, purpose-separated `SafeReference` values.

Generate the dependency snapshot and full-adoption manifest in the consuming
repository. Require the complete expected capability and integration set in CI,
but pass that expectation as data; never import the workload from reusable CI.
Reject duplicate manifest entries and recompute readiness from detailed records
instead of trusting summary text alone.

Bind tested adoption to an authoritative test artifact. A consuming application
should derive `tested=true` only from a non-empty JUnit report with zero failures
and errors. Run dependency direction, full adoption, evidence schema, and
evidence redaction as concrete required profile checks; listing a control in
profile metadata without executing it is not conformance.

## Produce once, deploy exactly that candidate

The downstream CD system should consume the `ReleaseCandidate` and its artifact
digests. It must not rebuild or substitute artifacts during promotion. Deployment
mechanics and cloud-specific verification belong to the CD/deployment adoption
layer, not `agentic_harness_delivery.ci`.

For OCI workloads, the adopter should bind the image descriptor, SBOM, scanner
result, and signature result as separate content-addressed artifacts. Promotion
must consume the registry digest, never the diagnostic tag. Registry-managed
signing and container-building APIs remain adopter integrations; the reusable
platform only enforces the evidence kinds and release policy selected by the
consumer.
