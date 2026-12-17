# Design Principles

1. **CI concerns, not evaluation concerns.** Evaluation datasets, evaluators,
   scoring, budgets, and suite aggregation live in `agentic_harness.governance.evaluation`. This
   package adds CI reports, evidence normalization, check policy, and release
   eligibility. It never re-implements evaluation scoring.

2. **One gate over mixed run sources.** An offline deterministic bundle, a
   synchronous managed result, and an asynchronous AWS-native evaluation job all
   become an `EvaluationRun`, so the gate treats them uniformly. The gate does
   not care where a run came from — only whether it passed its budget.

3. **Provider-neutral core, explicit provider adapters.** Managed evaluation
   calls and asynchronous polling are completed by `agentic_harness.governance.evaluation` before
   the CI core receives normalized evidence. Optional `integrations/aws`
   adapters own AWS-native provenance, OCI build, ECR, Inspector, and Signer
   mechanics. They import boto3 lazily and remain outside gate policy.

4. **Everything effectful is injected or workspace-confined.** The report
   directory, command executor, SDK clients, image requirements, and scanning
   hooks are parameters. Release artifacts are written atomically through a
   caller-owned `ReleaseEvidenceWorkspace`; the module has no hidden global
   state.

5. **Evaluation failure remains authoritative.** CI receives failed or missing
   managed-evaluation evidence as a failed required check; it never converts an
   unavailable or unfavorable Evaluation result into release eligibility.

6. **The exit code remains a contract.** CI systems gate on process exit status;
   `gate_exit_code` returns 0/1 and `run_gate` returns it after writing reports.
   `enforce=False` lets a caller produce reports without failing the build (useful
   for a report-only stage). This legacy flexibility does not weaken release
   eligibility.

7. **JUnit is the interchange.** The suite renders to a standard JUnit
   `testsuites` document so any CI system — AWS CodeBuild test reports included —
   ingests it without a bespoke parser. Markdown and JSON are secondary human /
   machine views.

8. **Depend only downward.** `agentic_harness_delivery.ci` depends on `agentic_harness.shared.config`,
   `agentic_harness.governance.evaluation`, and `agentic_harness.shared.contracts` only, and never on an
   application package. A repository boundary test enforces the
   no-application-imports rule.

9. **No evaluation, no release candidate.** Evaluation evidence is mandatory,
   non-empty, and passing. `ReleaseGatePolicy` can add workload checks but cannot
   disable evaluation.

10. **Evidence is immutable and content-addressed.** Public evidence models are
    frozen, reject unknown fields, use tuples, and reference artifacts by digest.
    Downstream CD consumes the evidence rather than rebuilding it.

11. **Policy declares; evidence proves.** `CICheck` states what is required,
    `CheckEvidence` records what happened, and the release gate compares them.
    Missing, skipped, errored, or failed required checks block release.

12. **CI owns build evidence; CD owns promotion.** The provider-neutral core
    emits portable release eligibility. Optional CI provider adapters may
    build, scan, sign, and publish immutable candidates from adopter-selected
    image requirements. Deployment, promotion, observation, and rollback remain
    CD/deployment concerns.

13. **Profiles are policy-bearing composition, not shell scripts.** A
    `CIProfile` declares required controls, credential posture, commands, and
    normalized evidence. Buildspecs invoke the workload profile but do not
    duplicate its quality policy.

14. **Credential modes are enforced environments.** Child processes receive an
    explicit allowlist, never the complete parent environment. Every tier uses
    a clean temporary home and disables undeclared shared configuration,
    shared credentials, legacy boto configuration, and instance metadata;
    credentialed tiers receive only adopter-declared variables.

15. **Protocol compatibility is a first-class release control.** API, MCP,
    tool, and structured-output manifests are generated and compared before a
    release candidate is produced. A deployment may consume the approved
    manifest, but it may not silently regenerate or replace it.

16. **Generic eligibility and production standards are distinct.** The generic
    release-candidate gate requires passing evaluation for portability.
    `ReleaseStandard` adds the cross-workload production invariant: a passing
    `managed-evaluation` check from an adopter-supplied approved provider.

17. **Delivery evidence is safe by construction.** Release and adoption
    telemetry contains bounded classifications and purpose-separated opaque
    references, never raw principals, revisions, prompts, payloads, documents,
    credentials, provider responses, stdout, or stderr.

18. **Diagnostics are separate operational artifacts.** Profile evidence may
    reference a bounded diagnostic filename, but raw command output never enters
    evidence. Optional diagnostic logs are permission-restricted and redact
    allowlisted credential values plus common secret and PII forms.

19. **Adoption is verified as data.** A complete workload can be required by CI
    through a generic adoption-manifest policy. Reusable CI never imports the
    workload or Core to prove that adoption.

20. **Telemetry is not release authority.** Publishing an evidence mirror is
    fail-open. Schema, redaction, dependency, adoption, evaluation, and release
    gates remain explicit authoritative checks.

21. **Tags identify executions; digests authorize promotion.** Every OCI
    candidate tag is unique to one build execution, and retries receive new
    tags. Digest-pinned external inputs and image labels establish provenance,
    while the registry-resolved digest is the authoritative handoff to
    scanning, signing, release evidence, and CD.

22. **Certification inputs are bound, not rediscovered.** CI accepts the exact
    AIGP plan digest, workload-adoption digest, source fingerprint, and
    normalized evaluation evidence from their owners. It compares them against
    `CertificationSuitePolicy` and embeds the proof in `ReleaseCandidate`, so
    the existing release signature covers the complete suite without CI
    depending on Testing or an application.
