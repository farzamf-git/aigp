# Enterprise agent Console

The Console connects governance, composition, certification, and execution
through an authenticated, scoped handoff. It uses the existing AIGP contracts;
AWS identity, deployment, signing, and verification stay in the configured
adopter. The SDK and its published package versions are unchanged.

## Working roles

| Persona (group) | Working areas | Authority |
| --- | --- | --- |
| Owner (platform) (`console-identity-admin`) | Owner: users, personas, scopes, identity, settings | Assign users to personas and spokes. Disable or enable a Console user as an owner step: `PUT /v1/admin/users/{username}/enabled` audits the request and returns the exact Cognito commands; the Console makes no Cognito write. |
| Control (`console-admin`) | Control, overview, Fleet, releases | Set universal bindings, activate application profiles, archive unused board entries, and delete a dropped use case (`POST /v1/admin/use-cases/{id}/delete`). |
| Build (`console-builder`) | Build, overview, releases | Compose systems, validate, certify in CI, and nominate a candidate for an authorized target. |
| Execute (`console-operator`) | Execute, dashboards, observability, human review, Fleet, releases | Prepare a deployment, approve its exact plan, execute, roll back, inspect verification, review and raise findings. The former observer and viewer groups are merged in. |
| Super user (`console-superuser`) | Every persona's menu | Every read action plus the Owner's actions. |

Control does not implicitly inherit Build or Execute authority. A
person can receive multiple explicit assignments; each action still has its
own scope grants. Hiding navigation is an affordance, while the API authorizes
each operation. An unauthorized bookmark displays an access boundary before
fetching that area's payloads.

The hosted reference signs in through the existing AIGP Cognito pool
(`us-west-2_EXAMPLE11`, "aigp-console-shared-users"; COA also signs in through
it since 30 October). `infra/templates/shared-identity.yaml` adds the AIGP app
client, the `aigp` resource server and the groups to that pool, and
`console.yaml` takes it as `ExternalUserPoolId`. An existing group passed with
`infra/tools/shared_identity.py --admin-group` maps to Administrator. The five
personas are the pool's live groups, which the template does not create:
`console-admin` (Control), `console-builder` (Build), `console-operator`
(Execute), `console-identity-admin` (Owner) and `console-superuser` (Super user).
Creating or assigning accounts is an identity administration operation;
changing an on-screen role label does not assign permissions.

`config/roles.json` (`personas`) owns this group map; `console-viewer` and
`console-observer` are removed.

The use-case delete needs `control:activate` and a reason. It refuses the demo
use case (`probe`, the only demo use case), any Console record that still names
the use case, and anything the live-resource check (the use case's
`aigp-np-uc-<id>` stack and its stage roles) still finds; without that check it
answers 503. It appends a `started` receipt before the first delete, then a
`completed` or `failed` receipt that names every delete done and the failed
step. The approved head is deleted first, so a stop part-way leaves no approved
record.

In production one person never approves their own request. In demo,
`separation_of_duties = false` in `production/hardening.toml` lets one person
approve their own request, and each such approval records
`separation_of_duties: "off (demo)"`.

> **Target design (plan CON-1, CON-2):** `spoke-*` groups and the rest of the
> per-persona menus. See [platform planes](../../../docs/platform-planes.html)
> and [the plan](../../../docs/ROADMAP.md).

## Routes added on 11 and 12 Dec

| Route | What it does | PR |
| --- | --- | --- |
| `GET /v1/control/bundles/content?scope_ref=` | The committed head plus the signed bundle and catalog it pins, read with the outbox's reader (sha256 pin and bundle digest checks). `control:read` on the scope; 404 without a head, 503 without the bucket, 502 when an object differs from its pin. | #848 |
| `POST /v1/control/arn-checks` | Up to 20 ARNs, each `exists`, `missing` or `not-checked`. Types the Console role cannot read, ARNs outside the Console's Region and account, and every AWS error (verbatim) are `not-checked`. No new IAM. | #848 |
| `GET /v1/build/use-cases/{use_case_ref}/stages/{stage}/package` | Read-only view of the approved hook-up's pinned kit artifacts in the one `BuildSourceBucketName` bucket (sha256 checked against the pin and the signed kit), the signed image digest and the stage stack's use-case key. | #850 |
| `GET .../stages/{stage}/memory` and `POST .../memory/strategy-drafts` | The stage Memory's strategies (`GetMemory` through the stage stack's `MemoryId`), and a draft of the kit's `MemoryStrategies` change checked with the hook-up gate's memory rule. No Console route calls `UpdateMemory`. | #850, #853, #854 |
| `GET /v1/observe/platform/logs` | Platform logs and traces across use cases inside the caller's `fleet:read` scope: a two-step Logs Insights query over at most 24 hours, allowlisted fields only. 503 unconfigured, 504 on a failed query, 502 on an AWS error. | #846 |
| `GET /v1/observer/session-link` | The AgentCore Observability console link of one Runtime session, built from config values, the runtime and the session; another Region or a bad ID fails closed. No AWS call. | #849 |
| `POST /v1/execute/durable/drain` | Writes the `DRAIN` override through the overrides write path for a use case with a registered AIGP hook-up flow. Cancel and drain answer 409 `DURABLE_NOT_AVAILABLE_IN_PROFILE` unless the hardening mode is production. | #847 |
| `POST /v1/execute/hookups/{hookup_ref}/rollback` | Needs an `Idempotency-Key`. The server assigns an attempt above every attempt of the stage; a retry with the same key returns the same run. `GET /v1/execute/durable/runs` sorts newest first by integer attempt. | #856 |
| `PUT /v1/admin/users/{username}/enabled` | Owner step: guards and audits the request, then returns the owner's Cognito commands. The Console makes no Cognito write. | #852 |

## Flow

1. **Control:** Choose an application/environment workspace and a capability.
   The visual editor and generated editable JSON describe the same bindings.
   The application's universal baseline is mandatory for all its systems.
   An application profile may add restrictions; it must preserve that
   baseline. Draft, resolve, check bindings, and activate an exact version.
2. **Build:** Select a system and bind its active Control profile. Configure
   agents, connections, evaluation, runtime requirements, and boundaries
   visually or through the generated manifest. Universal controls are visible
   and locked. Validate the composition and submit it to CI. CI preserves its
   setup snapshot, source, controls, signature, and evidence.
3. **Nominate:** Build selects a certified candidate and target.
   Nomination records the handoff; it creates no deployment job and grants no
   execution authority.
4. **Execute:** Execute selects a nominated candidate, prepares a plan,
   inspects readiness and provider effects, approves the exact digest, and
   executes before expiry. Changed controls, stale plans, missing nomination,
   or an incorrect digest require a fresh valid preparation/certification
   rather than bypassing the gates.
5. **Verify and monitor:** Fleet identifies the last verified deployment per
   application/environment/target, its certified setup, system version, source,
   actor, and lineage. Releases separates AIGP packages from the complete
   verified agent-system release history.

## Release evidence review

Control defines the evidence a release needs before Build builds: the hub
catalog's `ci_cd.required_evidence` items (each names its kind: CI gate,
evaluation, Guardrail, IAM report or docs, and what green, yellow and red
mean), each evaluation the Control profile or the system requires, and the CI
signature. Build reads the list, builds, and submits the evidence with the
release (`POST /v1/control/releases`, field `evidence`). Without a CI worker the
local candidate is `submitted`, not certified, and its signature item is red.

The Controller's Candidate reviews list every required item: green (present
and passed), yellow (present, partial or stale) or red (missing, failed or
unreadable, with the cause; a missing evaluation shows `EVIDENCE_MISSING`).
The colours are advisory and nothing refuses on its own. The Controller
decides: **Send back** with a reason (the release stays open and Build submits
again) or **Accept**, which stores the colours the Controller saw. The
Controller then approves the candidate, which approves its records in the
stage's Agent Registry. A red item is never reported as passed.

Architecture, Guides, and Lineage cabinets sit beside the workspace. Opening
and closing them preserves in-progress configuration edits. The unified
workspace selector displays an application and its environment once.

## What observations establish

Universal controls are capability references enforced at composition and
deployment boundaries. The adopter implements the referenced capability;
binding a policy profile is not evidence that a policy engine executed.

Likewise, deployment verification establishes what was installed and checked.
An adopter runtime inventory supplies observed running/stopped status, owner,
location, freshness, and evidence. Only an observation matching the exact
candidate, target, application, environment, and deployment period can mark
runtime telemetry fresh. Missing or expired telemetry remains unknown/stale.
Deployment health requires an observation bound to the exact application,
candidate, target and deployment, in the same environment and execution period.
Unbound component or environment health stays in the environment overview and
cannot establish a deployment's health. Health and current runtime observations
remain separately evidenced.
See [runtime-inventory.md](runtime-inventory.md) for the provider-neutral seam.

The reference workload proves the configured SSM/SQS deployment and data path
(target: the reference worker becomes the starting image of the
`onboarding-agent`, plan v27).
It does not establish that arbitrary AgentCore, MCP, model, or external agent
workloads are running.

## Board retention

Overview columns display at most two recent entries. Complete authorized
history remains available through the workspaces and release records.

Control can inspect a dependency preview and remove unused projections
from the active board. Nominations, deployment and approval history, jobs,
commands, evidence, and provider leases protect referenced objects. Applying
the preview checks fresh dependencies and transactional version fences.
Archives preserve original records, signatures, setup, evidence, and
idempotency replay. They do not delete provider resources or release artifacts.

The read-only `infra/tools/enterprise_cleanup.py` inspection tool uses the same
planner. It has no apply mode; archival uses the authenticated retention API.
See [enterprise-validation-matrix.md](enterprise-validation-matrix.md) for the
positive, negative, recovery, and evidence boundaries.
