# Console journey and payload audit

This audit extends the [UI inventory](ui-checks.json) through HTTP validation,
authorization, stored state, worker commands, and returned evidence. The
[wire inventory](wire-inventory.json) is generated from the API's OpenAPI
document. It lists every declared operation, parameter, nested request and
response field, default, nullable value, enum, and constraint.

This document retains the earlier audit's detailed journey and repair ledger.
The target configuration and lifecycle design is in the
[platform planes page](../../../docs/platform-planes.html) and
[the implementation plan](../../../docs/ROADMAP.md). As of 2026-10-20, the
generated transport inventory contains 64 operations: 63 private `/v1`
operations and `/healthz`. The shell has eight workspaces (`/`, `/dashboard`,
`/control`, `/build`, `/execute`, `/observability`, `/hitl`, and `/releases`)
plus the legacy `/fleet` redirect, authentication, and shared cabinets.

Coverage refers to the recorded Console source and its declared contracts. It does not
mean every possible input value, arbitrary contents of adopter extension maps,
or every application that may adopt AIGP.

Evidence has three distinct classes:

- **Source-reviewed** inventories describe implemented controls, contracts,
  ownership, and test definitions. A definition is not a passing execution.
- **Controlled** checks use fixtures or induced browser/session states. A
  controlled check on the hosted origin remains controlled evidence.
- **Live** checks require an authenticated request, persisted record, or native
  provider receipt from the recorded deployment. Deployment presence, browser
  feedback, and a catalog declaration do not establish a provider outcome.

## Journey coverage

The earlier source inventory covered six routes (`/`, `/control`, `/build`,
`/execute`, `/fleet`, and `/releases`), authentication, and their shared
cabinets. Its 20 recorded journey families are:

| Journey family | Inputs and transitions | Outputs and boundaries |
| --- | --- | --- |
| Authentication bootstrap | Runtime configuration, existing credentials, renewal, logout, rejected sign-in, recovery navigation | Configured provider, token rejection, session/cache isolation and recovery |
| Authentication return | Bookmarked pathname, query and fragment; callback return state | Complete same-origin return; unsafe destinations rejected |
| Shell and authorization | Navigation, scope selection, persisted workspace, four roles and mixed grants | Action-specific scope, explicit environment parent, protected routes, missing/unassigned scopes |
| Overview | Workflow links, candidate/review summaries, task expansion | Certified-only candidates, retained full records, literal job output and unknown observations |
| Retention | Preview, cancel, retry and exact preview-digest submission | Dependency-protected history, fresh conflict review and session-bound cache updates |
| Control structured fields | Baseline/application modes, 13 capabilities, reference lists and modes | Governed bindings, pending locks and preserved edits |
| Control JSON | Focused/full JSON, malformed or conflicting edits | Synchronized documents, pinned version and retained invalid text |
| Control lifecycle | Draft, effective resolution, simulation, activation and rollback | Exact digest, stored findings and atomic audit evidence |
| Build topology | System/agent/connection selection, measured fit, zoom and pan | Narrow vertical layout; edited configuration does not imply live traffic |
| Build structured fields | Agent references, capabilities, edges, evaluation/runtime/boundary lists | Saved manifest propagation, guarded dependency removal and immutable Control bindings |
| Build JSON | Focused/full documents, save, invalid fields and conflicts | Exact round-trip, locked ownership and retained editable input |
| Build certification | Bind, local validation, source CI, candidate and target nomination | Durable command, historical certificate lineage distinct from current draft |
| Execute selection | Candidate, target, review, query selection and browser history | Full authorized selectors, preserved query/fragment and pending inputs |
| Execute review | Prepare, receipt inspection, exact-plan approval and execution | Declared readiness, effects, expiry, approved facts, job/events/evidence |
| Fleet | Deployment selection, observation and setup/lineage expansion | Verified deployment distinguished from runtime health; details load on demand |
| Releases | Package metadata and agent deployment history | Immutable source/version/evidence; package authority differs from sign-in |
| Capability catalog | Search/domain filters, 29 owner inspectors and progressive details | Read-only ownership, I/O, adapter seams, dependencies, evidence stages and source APIs |
| Capability URL state | Selection, unknown owner, tab/filter/history/reload | Preserved bookmarks and honest unavailable selection |
| Shared cabinets | Capability details, Architecture, Guides and Lineage open/close | Context and invalid edits preserved; reference content grants no authority |
| Recovery and accessibility | Retry, failed/uncertain requests, loading/empty states, keyboard and narrow layouts | Retained request keys, denied mutations, accessible controls and bounded error coverage |

The earlier source ledger recorded **173 interactive, field, and table occurrences**,
**41 API wrappers** (including unused aliases), **one direct bind-control
request**, and **seven authentication network families**. These are source
counts, not counts of rendered clicks or executed endpoints. The catalog has
**29 owners**: 27 canonical capabilities plus Core and Testing. Its **87
source-declared public API symbols** and referenced source, blueprint, and
certification paths were checked against the catalog authority. No application
adoption or runtime status is inferred from those references.

The earlier transport audit exercised **54 declared operations**, including
the application's `/healthz`, with 63 controlled HTTP exchanges and four fixture
worker commands. That snapshot contained **53 private `/v1` operations**;
`/healthz` is not a CloudFront route. The older **44 operations / 43 private
routes** and these 54 operations describe historical source snapshots, not
the current 64-operation contract.
Local transport tests use explicit fixture worker, approval, and dispatch ports.
They do not count as AWS execution. API-only ports include operational/release
projections, resilience override and finite SSE replay; an API operation is not
automatically a rendered UI action.

Field probes traverse complete input models, including defaulted and nullable
fields, nested objects, and array items. They reject wrong shapes and unexpected
command fields, then compare stored state before and after. Separate semantic
probes cover non-finite numbers, digest and key bounds, opaque reference
round-trips, graph ambiguity, dates, versions, paired permissions, registered
security domains, durable command tampering, returned worker bindings, and
unsupported reference compositions.

## Repaired boundaries

The current audit repaired these additional boundaries:

- Protected object lookup now follows the required plane action check, before
  object existence can be disclosed. Subsequent resource and scope checks still
  apply, including Build-specific CI reads.
- Queued execution rechecks review state, expiry, and exact approval bindings
  immediately before calling the adopter. Readiness, approval, and execution
  validate the complete neutral receipt, declared checks, preview coverage,
  target, chronology, and allowed replacement/removal effects. An empty check
  list is valid only when no checks are declared.
- Execution results must retain the approved plan, receipt, expiry, and
  governance facts. Rejected outcomes retain those original facts and produce
  failure or reconciliation evidence. Provider reconstruction, signatures,
  volatile rechecks, and provider policy remain adopter/Delivery responsibilities.
- Control mode changes and Build system/candidate/target selection cannot reset
  a pending mutation or relabel its result. Workspace resolution prioritizes
  explicit parent and environment identities over ambiguous human names.
- The locked capability strip remains visibly keyboard focusable and scrollable
  while governance is loading or unavailable. Capability button
  names include their visible counts, states, and summaries. The account menu
  includes its displayed identity; accessibility scans
  cover both A and AA checks from WCAG 2.1.
- Subject changes and session endings clear private cache/editor state;
  same-subject renewal refreshes grants and scopes while preserving edits.
  Sign-out clears the saved workspace synchronously, shows its pending status,
  and fences late renewal and credential use until the provider flow completes.
  A synchronous session-origin guard and mounted check prevent a late cleanup
  response from restoring the previous session's preview after cache clearing
  or route unmount. This guard does not cancel an accepted server mutation.
- Cleanup requires a usable, fresh preview and submits only its displayed digest.
  A conflict requires explicit successful reload; fetching/error/empty states
  cannot archive, and pending apply locks closure. The API previews all
  applications authorized for `retention:manage`, independent of the selected
  application.
- Execute follows a late result only while the originating browser URL and
  history entry remain current. Sign-in and Release tab navigation preserve
  the fragment as well as the query. Fleet job details mount only after their
  row expands.
- Overview counts only certified candidates. Empty provider previews say
  “No resolved effects.” and cannot claim provider-confirmed no changes.
  Plain reference inputs describe entry of a configured profile reference.

The earlier audit also established these retained boundaries:

- List and detail responses enforce the same action, resource scope, and hosted
  security domain. Deployment jobs and evidence require access to both their
  application and environment.
- Mutation DTOs reject unknown fields. Invalid override dates and non-finite
  numbers return validation errors instead of server errors.
- Opaque references round-trip through encoded paths. The AWS storage adapter
  rejects keys exceeding its UTF-8 byte limit before making a storage request;
  the neutral reference model remains independent of DynamoDB.
- Loop bounds apply to individual edges, so a bounded edge cannot hide an
  unbounded parallel cycle. Cycle checks also handle long acyclic graphs without
  depending on Python's recursion limit.
- Activation, rollback, and command submission persist related records together
  with revision/version checks. Idempotent overrides preserve their original
  result even after a later update.
- CI, preparation, and execution workers accept only the exact durable command.
  Candidate and review results must preserve its ownership and bindings.
  Unsuccessful outcomes cannot become successful jobs.
- Hosted source revisions come from the adopter's `source_revisions` configuration,
  not a caller-supplied revision or a mislabeled composition fingerprint. The
  reference adoption binds the exact committed hosting source in both API and worker.
- AWS separates API command snapshots, command results, and composition evidence
  into dedicated writable partitions. Provider journals, leases, and worker
  evidence retain their worker-only write permissions.
- The browser keeps a pending mutation's request key across an uncertain response
  and reload. Changed payloads, composition snapshots, or identities receive
  separate keys. Logout removes pending keys.
- Validation and worker failures retain real evidence. Control activation and
  rollback point to stored audit events. Binding checks no longer invent proof.
- Browser response types and the field inventory come from the API schema,
  including the SDK-owned deployment receipt. Drift tests prevent partial
  handwritten browser models.

Some permission probes use grants narrower than the currently deployed role
matrix. They demonstrate an enforcement defect for those grant configurations;
they are not evidence that an existing hosted user read another tenant's data.

## Capability limits

Control simulation checks required bindings; it does not run every policy or
guardrail. The Console does not define universal profile inheritance semantics:
an adopter must supply an already resolved profile. Inherited input is rejected
rather than presented as resolved.

Local testing validates composition. `sandbox` is rejected because the Console
does not implement that mode. Real workload certification belongs to the
adopter's CI worker.

The AWS reference worker (target: the starting image of the `onboarding-agent`,
plan v27) certifies only its known composition and governance
bindings. It tests deterministic digest cases and an SSM/SQS data path. It does
not demonstrate Bedrock, AgentCore, MCP, COA queries, or arbitrary adopter
workloads. Direct promotion remains a development-only path; hosted execution
requires a reviewed receipt and approval. Operational projections are not a
complete live telemetry implementation; unknown metrics remain unknown.

SSE is a finite replay of recorded events, not a continuous subscription.
Uncertain running provider operations require reconciliation. The audit does
not manufacture destructive CloudFormation changes or unknown execution
outcomes in the shared environment.

Browser checks use Chrome and narrow/touch emulation, not physical mobile devices
or Safari. Recovery navigation is tested without requesting email or resetting
existing users' passwords. The existing pool's MFA configuration is retained.

Inventory completeness does not imply the full Cartesian product of role,
scope, endpoint, value, error, device, and asynchronous timing. Controlled
definitions directly exercise all 13 Control reference fields in baseline and
profile, list add/edit/remove, single-reference null/set, and all three supported
modes. Build definitions cover nine agent references, capability references,
connection contracts, authority, termination, context and verifier dependencies;
evaluation/runtime/boundary/output lists; source/destination and verifier
choices; focused/full JSON synchronization; and saved immutable bindings.
Maximum-iterations definitions assert `3` and cleared `null`, actual local API
422 rejection, and preserved edits for `0` and `101` against the declared 1–100
bound. These assertions require matching execution receipts; they do not cover
every field value, source/destination pairing, error/timing combination, native
drawer resize, or modified-click permutation. Generic OIDC/Entra acceptance,
arbitrary adopter adoption, positive runtime telemetry, and all provider/recovery
outcomes require separate evidence.

## Reproduction and evidence

The durable inventory and contracts above are distinct from deployment-specific
acceptance. In this audit, the first local source batch passed **114 controlled
browser cases and 54 frontend unit tests before the late cleanup session guard**.
After that guard, the session unit file passed **16 checks** and TypeScript
passed. The backend audit passed **382 checks**, followed by **33 focused
receipt/worker/contract checks** after switching to the SDK's public readiness
facade. These receipts have different source scopes and must not be combined
into a final-source acceptance count.

Final acceptance requires the current controlled, hosted, and CI records. The
**11 hosted journey definitions** include actual owner sign-in bookmark
pathname/query/fragment assertions and successful dependency-safe retention
with persisted archive and protected-lineage checks. Their definitions are
distinct from acceptance receipts. The exported final report is authoritative
for exact source and test hashes, discovered/pass/fail/skip/flaky/retry counts,
live request/persisted/provider evidence, cleanup, and remaining limits.
Preserve earlier failed attempts and pre-guard passes under their original
source attribution; do not relabel them as the final run.

The local contribution is recorded under
`build/console-final-journey-audit/text-and-coverage/`: `coverage-ledger.json`
links the 20 families, claims, contracts, tests, and evidence classes;
`interaction-inventory.json` records source controls and network/field shapes;
`owner-source-review.json` records the 29-owner source/API authority.
`collect-coverage.py` regenerates those source snapshots without claiming
execution. The backend and frontend contribution reports retain repaired
reproductions and their scoped test receipts. Export this ignored evidence
package with the final report rather than treating local build paths as a
published artifact.

Run from the repository root:

```sh
uv run python -m aigp_console_api.openapi
uv run python -m aigp_console_api.wire_contract
AIGP_CONSOLE_PAYLOAD_REPORT=build/console-journey-payload-audit/payloads.json \
  uv run pytest apps/console/api/tests tests/architecture/test_console_boundaries.py
```

Run `npm run build`, `npm test`, and `npm run test:e2e` from `apps/console/web`.
`AIGP_CONSOLE_AUDIT_DIR` can select a separate browser evidence directory.
The hosted suite must run through the documented `validate_hosted.py` tool so
temporary role accounts are provisioned without invitations and removed even
after a failure. It also probes nested invalid inputs against the real API and
verifies that rejected requests do not create jobs or change the saved system.
It reads every private API surface, including finite SSE replay and the
API-only operational projections. A missing legacy promotion is checked as a
real 404; unsupported or unauthorized hosted mutations are rejection coverage,
not successful execution coverage.

Set `AIGP_CONSOLE_PAYLOAD_DIRECTORY` for hosted payload evidence. Captures include
only Console API requests/responses, status, cache policy, and idempotency keys.
They exclude OAuth exchanges, passwords, cookies, and authorization headers.
Token-bearing browser traces remain disabled.

Backend changes require the full guarded hosting bundle, not the web-only path.
The receipt binds a clean committed source, the published SDK wheels, Lambda
asset, account, region, callback origin, and CloudFormation effects. Preserve the
existing Cognito snapshot and compare the deployed source and asset hashes.
Record actual counts, live results, cleanup, and remaining limits in the
deployment-specific evidence report.
