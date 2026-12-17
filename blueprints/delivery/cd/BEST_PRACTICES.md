# Best Practices

## Promote digests, never mutable tags

Populate `SignedReleaseReference` from the CI release manifest. The manifest and
release digests must identify the exact bytes evaluated and signed by CI. Add
one `DeployableArtifact` per independently deployable unit, using a logical ID,
an immutable provider reference, a SHA-256 digest, and a media type.

## Bind certification before promotion

Place `CertificationSuiteBinding` inside the signed release manifest and enable
`require_certification_suite_binding` for production. Bind the exact AIGP
plan digest, workload-adoption digest, source fingerprint,
evaluation-evidence digest, and release-artifact digest. The release verifier
must separately verify the signed manifest digest, retrieve and hash the
referenced evidence;
the CD policy then rejects a tuple from another source or release before any
external port or deployment mutation runs.

Do not copy AIGP execution logic or workload-specific validation into CD.
Those owners produce evidence; CD verifies immutable binding and promotion
eligibility.

Use `ArtifactBindingMode.EXACT` for shared and production environments. The
deployment adapter must return the complete applied set. CD rejects:

- a candidate that reports no applied artifacts;
- a missing approved artifact;
- an undeclared extra artifact;
- a changed immutable reference, digest, or media type.

`RELEASE_ID` exists only for incremental migration of legacy adapters. It still
checks release and target-environment identity but cannot prove byte-for-byte
deployment fidelity.

Certify the local state machine, artifact binding, and integration contracts
before a provider-live promotion; reuse the exact resulting plan/source digest
for live evidence.

## Verify before authorization and mutation

The fixed order is provenance verification, promotion authorization, pre-deploy
gates, rollback capture, then candidate deployment. No deployment API should be
called for an unverified or unauthorized release.

## Preserve the verification claim scope

Use `VerificationScope.FULL` only when the verifier checks both exact
approved-versus-applied artifacts and the workload alarms required by the
environment policy. Use `RELEASE_POINTER` for a narrow pointer check and retain
that scope in evidence. Never translate a release-pointer success into
"deployment healthy," "alarms clear," or "exact release deployed."

Resolve the scope through `BaseCdConfig.resolve_verification_contract()` and
persist the returned contract in the deployment plan. Treat that plan contract
as authoritative during verification. Environment variables and CLI flags are
compatibility inputs only: parse them through the reusable profile and reject
them when they differ from the plan.

Production certification should normally require `FULL`. If a pipeline uses a
separate pointer stage, treat it as additional evidence rather than a substitute
for the full post-deploy verification.

## Pin and independently verify the detached verifier

Use the CD-owned `NotationGoDetachedVerifier` with pinned checksums for the
verifier executable, AWS Signer Notation plugin, and trust policy. Require exact
trusted identity, signing-job reference, and signing-profile version. Treat a
non-zero exit, malformed JSON, digest mismatch, trust mismatch, or revocation
status other than `VALID` as a release-verification failure.

Build the verifier from `tools/detached-signature-verifier/` and promote that
tool by immutable digest. Do not replace cryptographic verification with a
successful Signer API status or an unverified signature-envelope reference.

## Require rollback points in shared environments

Keep `require_rollback_point=True` for staging and production. The rollback point
must capture all independently mutable references needed for a transaction:
runtime versions, Gateway targets/routes, Registry records, prompts, guardrails,
policies and infrastructure configuration.

For CloudFormation, retain the exact previous template, parameter values, tags,
execution role, capabilities, and notification ARNs. Do not use
`UsePreviousValue` for rollback: after a candidate update, it refers to the
candidate's current value rather than the value that existed before promotion.
Treat a `CREATE` change set's `REVIEW_IN_PROGRESS` placeholder as a new stack,
not as an existing rollback source.

## Make deployment ports idempotent

Use `PromotionRequest.promotion_id` as the idempotency key for candidate deploy,
cutover, finalization and rollback. An AWS-native workflow may retry a task after
a timeout even when the first call completed.

Persist the terminal result atomically. If append-only history exists without a
terminal result, stop automatic replay and require read-only reconciliation;
re-executing an uncertain change set can turn a recoverable timeout into an
unintended rollback or duplicate mutation.

## Translate provider data at the adapter edge

Keep OCI image objects, object-store versions, infrastructure template hashes,
runtime versions, and vendor SDK response types outside `agentic-cd`. Convert
them to `DeployableArtifact` before invoking the coordinator and convert the
actual deployment output to `CandidateDeployment.applied_artifacts`. Do not
copy provider matching rules into the policy package.

## Keep gates focused and named

Each gate should answer one policy question and return evidence. Use separate
requirements for contracts, evaluation, health, FinOps, registry/Gateway
consistency and durable-workflow safety. Do not return one opaque "everything
passed" result.

Optional gates may report failed or unavailable evidence without blocking.
Required gates fail closed on every outcome other than `PASSED`.

## Put approval immediately before cutover

Model manual production approval as a required `PRE_PROMOTION` gate. Candidate
deployment and verification may complete before approval, but stable traffic
must not change until approval evidence passes.

## Observe after atomic cutover

The deployment port owns the atomic switch; the observer owns the bounded
window. Configure samples and tolerated failures in `ObservationPolicy`. A
single successful probe is not sufficient for a critical multi-agent system.

## Treat deployment exceptions as possibly mutating

An API timeout does not prove that deployment failed before mutation. The
coordinator therefore attempts rollback after a candidate deployment exception
when a rollback point exists. Adapters should make rollback safe when the
candidate reference is unavailable.

## Preserve safe evidence

Evidence attributes should contain IDs, versions, counts, decisions and report
references, not prompts, customer data, credentials or raw exception messages.
The coordinator deliberately records exception classes only.

## Mirror the result durably

Use `PromotionRecorder` for traces and incremental audit events, and persist the
returned `PromotionResult` in the AWS-native workflow's durable state/evidence
store. The recorder is a mirror: recorder unavailability must not conceal the
state machine's own complete result.

## Compose identity-aware telemetry with safe references

Create `DeliveryEvidenceContext` in the application composition root after
identity resolution. Use keyed, purpose-separated references for journey,
release, promotion, actor/workload, application, and adoption correlation.
Never pass raw principal IDs, email addresses, pipeline session IDs, ARNs, or
credential material as those references.

Use `EnvelopePromotionRecorder` beside the durable recorder. The envelope
projection intentionally discards summaries, arbitrary attributes, artifact
locations, provider payloads, and raw request correlation. Telemetry failure is
fail-open, but the durable promotion result and audit evidence remain
authoritative.

## Escalate rollback failure

`ROLLBACK_FAILED` means the previous state was not proven restored. Page an
operator, freeze further promotions to that environment, and retain both
candidate and rollback evidence for reconciliation.

## Certify the complete delivery chain

Do not equate pipeline success, a healthy stack, or a passing promotion result
with release certification. Join the signed CI candidate, deployment plan,
terminal promotion result, append-only history, rollback snapshot, independent
deployment verification, and current-source live certification matrix. Reject
missing artifacts, mixed release identifiers, mismatched source revisions, and
history without a consistent terminal result.

Local fake-port and evidence tests prove orchestration behavior, not the live
environment. Claim live certification only after the actual release, promotion,
post-deploy verification, and rollback controls have been exercised with
retained evidence.

## Import from ownership modules in new integrations

Prefer:

```python
from agentic_harness_delivery.cd.contracts import DeployableArtifact, SignedReleaseReference
from agentic_harness_delivery.cd.orchestration import PromotionCoordinator
from agentic_harness_delivery.cd.policy import require_candidate_artifact_binding
```

Package-level and historical flat-module imports remain available for existing
consumers, but they are compatibility surfaces rather than implementation
locations.
