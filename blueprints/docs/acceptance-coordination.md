# Application acceptance and shared infrastructure coordination

This is a generic Console Onboarding capability, independent of the public
Runtime SDK. Its controlled tests do not establish native provider acceptance.
An installed trusted owner port and an explicitly reviewed native phase are
required before using it against an existing uncertain operation.

Target (plan SIM-2, EXE-1): this coordination family is to be replaced by the
per-stage hook-up flow in Execute › Deploy lifecycle, with one signed window
in hours (default 4 h in prod, 8 h in demo). See the [platform planes page](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

## Ownership and stable identity

`CoordinationBinding.identity_material` has exactly three shared-infrastructure
fields: `domain`, `security_domain_ref`, and `shared_resource_ref`. An
application-acceptance binding additionally has `application_ref`,
`environment`, `scope_ref`, `workload_client_ref`, and `tool_binding_ref`.

`identity` is `coordination:<domain>:<sha256 of canonical identity_material>`.
The schema version, source/configuration/release digest, adapter version, plan,
attempt and secret version are excluded. Trusted owners must resolve aliases
and equivalent provider bindings to the same underlying client/tool identity.
Infrastructure identity does not vary by application.

The approved adapter's target resolver must yield that exact canonical
acceptance identity. An unrelated string or a different codec fails validation.
The ordinary exclusive `TargetFence` claim still decides the winner for two
plans on the same acceptance identity. Different approved application/client/
tool bindings can hold separate acceptance leases.

## Review and authorization sequence

All new records are sidecars. Historical `OnboardingPlan`, `PlannedEffect` and
`EffectPrecondition` serialization and digests are unchanged.

1. `CoordinationService.create_review(binding, principal, key, envelope)`
   consumes `MutationEnvelope[CoordinationReviewPayload]`. The payload names
   only the legacy operation/effect/identity and requested binding, plus
   optional `legacy_scope_ref`. It cannot supply preservation digests, evidence,
   financial amounts or an owner assertion.
2. The service loads the exact binding, operation, effect, plan/status, job,
   grant, legacy fence and any declared approval/external records. It checks
   canonical plan content, immutable effect/command bindings, unresolved fence
   ownership/epoch and absence of live old mutation permission. The original
   payload bytes are verified through the existing scoped artifact repository.
   An activation plan's exact retained `EffectiveBindingSnapshot`, source
   revision, SDK release and canonical artifact bytes are preserved subjects,
   including a snapshot revision check in the new intent transaction.
3. The trusted owner port verifies the signed implementation/effective
   authority classification, source, current configuration, old dispatch
   exclusion, participating-writer exclusion and preservation of financial
   obligations. Missing, false, unsupported or stale proof fails closed. The
   original outcome stays explicitly unresolved.
4. The review stores canonical preservation digests and a current shared-
   infrastructure fence absence or exact revision/digest. An unresolved
   infrastructure maintenance hold blocks acceptance.
5. `read_subject(binding, review_ref)` returns an existing `ReadSetSubject`
   with kind `coordination-review`, exact review revision/digest and bounded
   owner freshness. A fresh activation plan includes this subject. Preparation
   uses `check_plan(..., require_authorization=False)`; it cannot dispatch.
6. `authorize_acceptance(binding, principal, key, envelope)` consumes
   `MutationEnvelope[CoordinationAuthorizePayload]`, with the review reference/
   expected revision in the envelope and exact fresh plan/effect in its payload.
   It requires the finite `onboarding:fence:authorize` action and a current
   delegated owner grant. Wildcard development grants are not a substitute.
7. The immutable authorization binds that review, exact plan digest, effect,
   payload, source/configuration and owner grant/evidence. Its deterministic
   lookup key derives from scope, plan reference and plan digest. A separate
   status record handles revocation; revocation never edits the authorization
   or original legacy records.
8. Normal approval, Apply and execution grants retain their existing role/
   action requirements. The partition permission is an extra precondition,
   not a replacement for Execute approval or current execution authority.

The review must be created before the fresh plan, and authorization after it.
This avoids putting an authorization digest into the plan that the same
authorization must sign.

## Executable command surface

All paths below share
`/v1/onboarding/applications/{application_ref}/environments/{environment}`.
Mutations use the existing closed `MutationEnvelope`, `Idempotency-Key`,
expected revision and authenticated scoped principal.

| Method and suffix | Input/result | Required boundary |
| --- | --- | --- |
| `POST /coordination/owner-evidence` | `NativeCoordinationPublicationPayload` → versioned current owner receipt | Finite `onboarding:fence:authorize`, both scoped reads, current signed owner proof, exact expected revision and real released maintenance receipt |
| `POST /coordination/reviews` | `CoordinationReviewPayload` → `CoordinationReview` | `onboarding:plan`, both scoped reads and independent current owner evidence |
| `GET /coordination/reviews/{review_ref}` | Exact immutable review | Both scoped `onboarding:read` grants |
| `POST /coordination/plans` | `CoordinationPlanCreatePayload` → ordinary `PlanProjection` | `onboarding:plan`; explicit review selector; activation only |
| `POST /coordination/authorizations` | `CoordinationAuthorizePayload` → immutable authorization | Finite `onboarding:fence:authorize`, exact persisted fresh plan and current delegated owner permission |
| `POST /coordination/authorizations/{authorization_ref}/revoke` | `CoordinationRevokePayload` → mutable authorization status | Finite owner action; exact status revision |
| `POST /coordination/maintenance/reviews` | `NativeMaintenanceReviewPayload` → `MaintenanceReview` | Current finite owner action, both scoped reads, exact independently signed classification artifact and installed maintenance policy |
| `GET /coordination/maintenance/reviews/{review_ref}` | Exact maintenance-only review | Both scoped `onboarding:read` grants; no mutation permission |
| `POST /coordination/maintenance/holds` | `MaintenanceAcquirePayload` → `MaintenanceHold` | Current finite owner action, exact reviewed subject/revision, repeated independent classification and atomic participant/infrastructure checks |
| `POST /coordination/maintenance/continuations` | `MaintenanceContinuationPayload` → `MaintenanceContinuation` | Current finite owner action, exact hold subject/revision, additional installed approval for that immutable hold/manifest, and independently signed fresh continuation proof |
| `POST /coordination/maintenance/releases` | `MaintenanceReleasePayload` → `MaintenanceRelease` | Current finite owner action, exact hold subject/revision and independently signed fresh release artifact |

The coordination plan payload adds only `coordination_review_ref` to the
existing request shape. The stored historical plan contract gains no new
fields. Approval and dispatch then use the ordinary
`POST /plans/{plan_ref}/approval` and `POST /plans/{plan_ref}/apply` journeys.
The owner permission does not let a Builder approve or execute a plan.
Maintenance mutations re-resolve the configured IdP identity and current finite
grants before and after native reads. Read-only review visibility does not
authorize any hold, release or deployment. Hold/release command results and
their state changes commit in the same transaction: a failed CAS cannot leave
an idempotency result for work that did not complete.

## Independent native owner proof

An `ApprovedCoordinationPolicy` belongs to the deployment-reviewed application
adapter authority. The application descriptor must declare the optional
`coordination_binding_resolver` exactly when that policy is approved. An
unapproved hook, a missing hook or a noncallable hook prevents composition.
An adapter without a selected policy retains its historical canonical digest.

The policy pins the original operation/effect/snapshot digest, original source
identity and archive descriptor, exact shared resource and client/tool binding,
finite native read selectors, and a separate set of platform owner signers.
Application source-signing authority does not confer owner-signing authority.
For an original activation snapshot, the source identity digest covers its
`source_revision` and `sdk_release_ref`; original archive bytes are checked
separately in the original scope. Expired historical registration is not
reapproved or required to become current.

Native read selectors are closed metadata views of tool and participating
writer configuration, machine identity, shared route, and exact old financial
records. Tool/writer views include code digest, runtime, architecture, layers,
timeout and an environment digest. Secrets, complete environments, request
bodies and arbitrary unprojected provider attributes are not exposed. Native
reads require exact account, Region, resource and approved DynamoDB partition
authority. Changed fingerprints, unavailable accounting, unexpected scope or
unknown coverage fail closed.

`NativeCoordinationOwnerStatement` authenticates these fingerprints, exact
legacy source/payload/archive, complete financial and participant inventories,
and a real released maintenance receipt. The statement's original outcome is
always `unresolved`. Its validity is finite within thirty minutes; review,
maintenance and execution permissions have their own shorter bounds.
Slow parallel reads cannot extend any timestamp. An actual released
maintenance receipt is checked before and after native reads, and publication
atomically checks its hold/status/release/infrastructure and legacy revisions.

The policy selects a stable scoped `owner_evidence_ref`. It does not embed the
envelope artifact digest or current runtime fingerprint. The signed envelope
and its statement digest are published as a separate current evidence receipt
after the final source/configuration and native state are known. This avoids
both a configuration/envelope cycle and a function-environment fingerprint
hashing a configuration that embeds that same fingerprint. Initial publication
requires revision zero. Refresh requires the exact current receipt revision,
an independently signed statement with a strictly later start, and a distinct
owner grant that has never been used for this policy. The previous envelope,
artifact inventory, command result, reviews and authorizations remain intact.
Its signature is authenticated at its original publication time; an expired
historical grant never becomes current permission.

The current receipt and both old/new artifact inventories commit atomically.
Normal artifact reads enforce scoped read actions. Reviews bind the current
receipt's exact revision and digest. Refresh invalidates the older review;
it cannot silently renew an existing plan or authorization. Its revision also
joins dispatch and completion transactions, preventing a concurrent refresh
from changing permission between verification and a state transition.

## Scoped reads and owner contract

Same-scope review payloads may omit `legacy_scope_ref`. Cross-scope review
creation requires the new scope's `onboarding:plan` and an exact
`onboarding:read` grant for the legacy scope. The legacy plan must identify its
exact environment-binding key; no table scan or unbounded discovery is used.
Its security domain must match the new binding.

`get_review` and authorization require both exact read grants. A worker follows
only the immutable reviewed legacy keys using its installed owner authority.
Consuming the new scope's review subject does not grant access to another
application's payload. The current legacy environment binding is a preservation
precondition; the expired original source/plan is retained without requiring
that historical source registration to become current or reapproving it.

`CoordinationOwnerPort` supplies the gate methods:

- `review(binding, legacy_snapshot, requested_binding)` returns
  `CoordinationOwnerEvidence`;
- `authorize(binding, review, plan, planned_effect, principal)` returns
  `CoordinationOwnerGrant`;
- `current(binding, review, authorization, plan)` returns
  `CoordinationCurrentState`.

These are installed owner ports, not request-body fields. Owner evidence has a
maximum five-minute validity. The current source/configuration and actual
provider timeout/client/tool/routing pins belong in the owner read set and
current read-back. A changed binding does not silently retarget permission.
Owner grants expire within fifteen minutes and never outlive the plan or review.
Slow verification does not renew their timestamps.

## Completion after an authorized accounting change

Pre-dispatch gates still compare every native fingerprint with the signed
owner statement. The initial intent transaction additionally creates a
`CoordinationDispatchReceipt` containing independently read SDK budget-counter
baselines. It binds the exact operation, effect, plan, authorization, execution
grant and target epoch. Later send checks can only read that receipt; a missing
receipt never authorizes retrospective baseline capture.

After independent effect verification, completion uses a separate owner hook.
Immutable historical obligations and nonfinancial pins must still match.
For captured SDK counters, completion derives the exact reserve/commit change
from this effect's sealed reservation inventory and settled component amounts.
It checks unchanged keys, limits and schema, exact spent/reserved balances,
counter versions and timestamps. Reset, unrelated growth, missing evidence or
another operation's proof prevents activation.

Window keys come from the actual admitted reservations. An older untouched
window remains byte-identical across a UTC boundary. Exact transition coverage
applies to the signed captured keys; the consumer's independent verification
separately establishes settlement and bounds for newly admitted windows.

The final admission transaction includes current owner-publication,
authorization/revocation, execution-grant, binding, legacy-record, verification
and infrastructure checks, plus the same released acceptance epoch. A revoked
grant, new maintenance hold or later target claim prevents activation.
Completion permission cannot dispatch another request or resolve an older
uncertain operation.

## Atomic intent and maintenance exclusion

`dispatch_checks(binding, plan, operation, effect, execution_grant)` returns
bounded `Check` primitives. The executor must put these in the same transaction
as the new intent and exclusive acceptance fence claim. They check:

- exact old record revisions and canonical preservation content;
- the current new environment binding for a cross-scope review;
- immutable review/authorization and mutable revocation status;
- exact shared-infrastructure fence absence or reviewed idle revision;
- the new plan, operation and execution-grant revisions.

The service separately validates exact plan/effect/actor/scope/grant bindings,
the approved non-destructive registration, and current owner evidence. It
rechecks plan, review, owner permission and execution-grant expiry after
potentially slow reads. Root execution authority remains responsible for its
current permission recheck.

When combining checks with the executor's own checks, identical checks may be
deduplicated only if their expected revisions are equal. Divergent duplicates
are a conflict. Do not chunk an oversized safety transaction. After intent
claim, repeat the check-only transaction and current authority checks before
provider send. An already committed old intent is never replayed.

The infrastructure check is reciprocal, not sufficient by itself. A trusted
maintenance flow must acquire an exclusive infrastructure hold while atomically
checking the owner-complete inventory of participating acceptance leases.
Acceptance and maintenance must use the same canonical infrastructure key.
If not all participating writers are covered, owner evidence must deny.
Provider configuration outside the repository also needs an approved exclusion
or native precondition protocol; a digest read alone does not provide atomic
provider synchronization.

## Maintenance-only bootstrap and proof ordering

The first maintenance phase must not use the acceptance owner port to obtain
its initial review. That port requires already completed maintenance. A
distinct `MaintenanceReviewService` breaks this dependency using an installed
`MaintenanceClassificationPort.classify(binding, legacy, manifest)`.

The service consumes `MutationEnvelope[MaintenanceReviewPayload]`, names only
exact legacy keys and the reviewed maintenance manifest, and requires the
finite owner action plus both scoped reads. The trusted classifier independently
verifies original implementation/source/archive classification, actual BEFORE
state, complete participant inventory, old dispatch exclusion, conservative
financial preservation and the explicitly approved AFTER state. It supplies
no application acceptance binding or grant.

The resulting `MaintenanceReview` is stored only under
`coordination-maintenance-review` with phase `shared-maintenance-only`.
Classification is fresh for at most five minutes and its delegated permission
for at most fifteen minutes. Its exact legacy/snapshot and current
infrastructure preconditions are atomically checked at publication. Acceptance
review loaders, read subjects, plan preparation and authorization cannot consume
this record kind, even if a caller labels its reference as an ordinary review.

The required sequence is:

1. Install an independently approved `maintenance_policies` entry. It selects
   exact owner signers, original operation/effect/source/archive/payload and
   native read pins independently of acceptance effects or their optional
   descriptor hook. An unselected maintenance-policy list is omitted from the
   adapter's historical canonical representation.
2. Finalize a reviewed manifest with exact resource IDs, permitted operations/
   fields, BEFORE configuration, expected AFTER configuration, expected AFTER
   source digest and financial/preservation invariant digest. Expected AFTER
   source is mandatory for maintenance-only reviews; omission is supported
   only for historical generic manifest compatibility.
3. Publish the owner-signed classification as an immutable artifact in the exact
   selected application scope, then select its descriptor and the installed
   `policy_ref` through `POST /coordination/maintenance/reviews`. The request
   cannot select signers, native resources, read projections or proof booleans.
   `NativeMaintenanceOwnerPort` verifies the real signature, exact old source
   and actual currently installed/imported BEFORE source/configuration. It does
   not depend on importing or executing the not-yet-installed new source.
4. Select the resulting review through `POST /coordination/maintenance/holds`.
   Internally this calls `CoordinationMaintenanceService.acquire(...,
   review_kind="coordination-maintenance-review")` with an installed finite
   maintenance owner. It binds the exact manifest/complete participant
   inventory and atomically claims the shared infrastructure fence while
   checking every acceptance lease and legacy subject.
5. Perform only the owner-approved native maintenance under that hold.
   Core classification, manifests and records grant no AWS mutation permission;
   the trusted native runner retains its own reviewed deployment/ownership
   controls.
6. Import and authenticate the actual approved AFTER application source through
   its normal source inventory journey under the reviewed hold. Independently
   verify actual final source/configuration, exact native pins, participant
   exclusion and unchanged old accounting. Publish a fresh separately signed
   release artifact, then select it through
   `POST /coordination/maintenance/releases`. The source must equal the
   manifest's expected AFTER source; the original permission's BEFORE source
   is not silently carried forward as final proof. The release verifier
   re-verifies the original classification and requires every old financial
   pin's final digest to equal its independently signed BEFORE digest.
7. Resolve the actual `MaintenanceRelease` through `verified_receipt`, generate
   the fresh signed acceptance owner statement, and publish its separate
   immutable evidence. Create the ordinary acceptance review, fresh plan and
   separate authorization only after this phase completes.

Native maintenance packets use the closed
`application/vnd.aigp.coordination-maintenance+json` envelope and bind the exact
installed maintenance policy, phase-specific typed proof and native read
digests. The verifier injects the actual envelope `ArtifactRef`; that reference
is excluded from its own signed payload, avoiding an artifact self-hash cycle.
The current configuration contains finite selectors rather than their mutable
fingerprint values. Runtime environment/configuration digests therefore do not
need to contain their own future hashes.

An unresolved acceptance participant still blocks maintenance by default.
The separately installed maintenance policy may name a finite
`protected_participants` inventory for an explicitly reviewed repair. Each
entry pins the exact canonical acceptance identity, allocated scope, original
operation/effect, source/archive and payload. The independent owner signs a
`ProtectedMaintenanceParticipant` with a repository-built snapshot of the
operation, canonical plan, plan status, effect, expired or revoked execution
grant, job, original source snapshot and unresolved target fence. Independent
classification must prove bounded read-only acceptance, excluded dispatch and
preserved financial obligations; a paused function alone supplies none of
those permissions.

Review creation requires read authority for every protected scope before its
records or artifacts are loaded. Acquisition repeats that exact snapshot and
checks every protected revision in the same transaction as the infrastructure
claim. The protected application fences, epochs, grants and outcomes remain
unchanged. A missing, active, foreign, changed or unclassified participant
fails closed. Ordinary acceptance reviews cannot request this exception.
Release requires a fresh independent signed proof of the exact
`protected_inventory_digest` and `protected_records_preserved=true`, as well
as current owner authority, writer exclusion and native/financial read-back.
All protected revisions are checked again atomically; release changes only
the maintenance service's own infrastructure fence. Identical shared record
checks may be coalesced, but conflicting conditions or writes are rejected,
and the complete command remains within one transaction of at most 100 items.

This permission does not resolve an original UNKNOWN or a later acceptance
whose business response was lost. It cannot mark acceptance verified, clear
its application fence, manufacture a provider outcome, refund a charge or
authorize a replay. Such lifecycle resolution requires its own independently
reviewed terminal proof and normal exact-claim CAS. The protected extension's
source and controlled tests do not establish deployed maintenance or native
acceptance.

Expiry never releases a hold. A historical expired classification can remain
an immutable preservation subject during a long deployment; release still
requires fresh independent provider read-back and permission. The released
receipt itself is bounded to five minutes. If any final proof is stale,
permission must be obtained again through its owner; timestamps, old rows and
unresolved financial obligations cannot be reset to proceed.

### Continuing an incomplete held phase

An expired hold permission can leave an incomplete native installation paused.
Ordinary acquire and review commands still reject its unresolved infrastructure
fence, and release still requires the originally reviewed final source and
configuration. A continuation is a distinct append-only authorization for that
same held scope. It does not amend the hold, replace its expired permit, advance
the epoch, release a fence, restore writers, or provide a final-completion
receipt.

Continuation is disabled unless the deployment independently approves an
`ApprovedMaintenanceContinuationPolicy` in the adapter's
`maintenance_continuation_policies`. The policy pins its own reference, the
original maintenance policy reference and digest, the exact hold reference and
content digest, and the held manifest digest. Missing, duplicate, foreign, or
changed approval fails closed. The optional list is omitted when empty, so
existing adapter hashes and original signed maintenance policy bytes remain
unchanged. Installing code alone cannot enable this capability.

The normal owner submits `MaintenanceContinuationPayload` through
`POST /coordination/maintenance/continuations`, selecting the original policy,
the additional continuation policy, exact hold subject/revision, and an
immutable signed `continuation` packet. Current finite owner and protected-scope
read authority are resolved through the installed IdP before and after native
reads. The proof preserves the original review/manifest, original ordered
participant inventory and fences, protected participants, infrastructure
fence digest/revision/epoch, invariant, and original before/final target
digests. The additional installed approval is checked before and after native
verification.

The proof's `configuration_digest` and `source_digest` identify the actual
installed partial state at issuance. They are checked against the current
approved composition and finite native read pins, rather than being presented
as the intended final state. Original independently signed financial read
fingerprints must still match. Verification lasts at most five minutes; the
new independent permission lasts at most fifteen minutes. Every original
preservation/protected/participant/hold/status/fence revision is checked in
the single conditional transaction that appends the continuation and normal
idempotency result. No original record is written by that transaction.

The resulting `MaintenanceContinuation` has its own content digest and retains
the exact signed proof and immutable hold identity. Idempotent replay returns
the historical record, without extending either time window. An independently
reviewed finite installer must verify actual normal admission, the continuation
content/signature, its remaining permission window, the original immutable
scope and current held state, fresh exclusions, and exact authorized native
attempts before performing any mutation. Authorized progress may change the
current partial configuration/source towards the unchanged final targets; an
issuance snapshot must not be overwritten to describe later progress.
Removing the installed opt-in prevents new issuance and does not renew or
rewrite an already issued record. A continuation cannot satisfy
`verified_receipt`; final release and acceptance keep their original separate
proofs and conditions.

Source and controlled tests establish this contract only. Enabling it for an
already held deployment requires an independently justified operator bootstrap
of the reviewed code and exact additive approval while preserving the current
source inventory, pauses, infrastructure ownership, protected intent, and
financial records. No such deployment authority or provider-live continuation
is established by this document.

These core services, signed native owner ports and HTTP commands are implemented
and exercised with controlled provider clients and actual local cryptographic
verification. The selected deployment must install its exact approved
maintenance/acceptance policies, signed immutable artifacts, finite identity
permissions and metadata-read IAM, then perform and independently verify a
reviewed native phase through the trusted deployment runner. Calling a private
repository write or using a controlled test owner as the production classifier
does not satisfy this requirement. No provider-live acceptance is claimed by
the source tests.

## Preserved uncertainty and remaining native gates

The original operation, plan, effect, grants, journals, legacy fence/epoch,
accounting amounts and evidence are never rewritten or released by this
service. Financial reservation/settlement belongs to its existing owner; the
core makes no financial writes. UNKNOWN conservative accounting remains
distinct from priced usage and provider-billed amounts.

A new acceptance call requires a new durable operation/request identity,
verified alias support, sufficient actual worker execution time, current
identity/routes/controls, bounded budget authority and independent business/
accounting/observability read-back. Source deployment, a successful
maintenance phase, inventory registration or a new fence cannot manufacture
those outcomes. A missing old request link remains missing.
