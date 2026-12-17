# Hosted AIGP Console

The Console composes AIGP's Control, Build, Testing, and Delivery capabilities.
Its authenticated UI uses the published SDK and approved provider adapters.
The core contracts remain independent of the selected service or use case.

Control versions, checks bindings, and activates reusable profiles. Approved
allocation policies supply inherited enterprise controls. Configuration
compilation locks mandatory parent values and validates declared boundaries;
provider adapters enforce the selected runtime policies. Build
binds a system to its active controls, validates it, and queues real CI. A worker
executes the adoption's required tests and signs an immutable candidate. Execute
prepares a provider change set and an expiring receipt, displays readiness and
resource effects, records approval of the exact plan, and queues execution.
Execution repeats the SDK's authorization, identity, freshness, baseline, and
effects checks immediately before mutation. Independent live data-path checks
must pass before the Console reports `verified`.

## Boundaries

- `api/work.py` defines neutral worker and approval-issuer ports and durable
  command orchestration. Provider implementations live under `providers/aws`.
- An adopter supplies projection, worker, and approval factories through
  `AIGP_CONSOLE_ADOPTION_FACTORY`, `AIGP_CONSOLE_WORKER_FACTORY`, and
  `AIGP_CONSOLE_APPROVAL_ISSUER`. The UI consumes neutral API projections.
- The deterministic reference worker (target name: the starting image of the
  `onboarding-agent`, plan v27) tests
  known digest cases and deploys an SSM marker plus an encrypted SQS data path.
  Its evidence applies to that bounded reference path. Native application
  onboarding uses separately approved, installed release adapters with signed
  source, shared-service bindings and independent activation evidence.
- Hosting installs the exact reviewed SDK release from its published, signed
  wheel bundle. Console API and SDK distribution versions are independently
  selected; inspect the build manifest rather than inferring one from the other.
  Workspace SDK sources are not installed in the hosting artifact.
- OIDC code with PKCE, access tokens, refresh rotation, and explicit tenant and
  scope claims protect the application. Development header authentication exists
  only when the API is explicitly configured for local development.
- CloudFront serves a private S3 origin and forwards `/v1/*` to the authenticated
  API without caching. Only known frontend routes are rewritten to `index.html`;
  authorization and API errors retain their status and body.

## Hosting

Run from a clean committed checkout with Python 3.12, uv, Node 24, and AWS
credentials for the explicitly declared account. The private SDK bundle must
contain the exact three signed release wheels, release binding and verification
receipts. Supply the signing public key that matches the reviewed trust anchor: the
environment file's `[release] public_key_spki_sha256`.

```sh
uv run python apps/console/infra/tools/build_bundle.py --environment ENVIRONMENT \
  --sdk-bundle /absolute/path/to/signed-release \
  --release-public-key /absolute/path/to/release-public-key.der
uv run python apps/console/infra/tools/host.py bootstrap --account ACCOUNT_ID --stack STACK_NAME
uv run python apps/console/infra/tools/host.py plan --account ACCOUNT_ID --stack STACK_NAME
uv run python apps/console/infra/tools/host.py deploy --account ACCOUNT_ID --stack STACK_NAME
```

Full bundle builds require a new output directory and reject existing files,
directories and symbolic links before building. Select a fresh `--output` path
for each reviewed candidate; preserve a failed build for inspection. The
builder validates installed file records before normalization: paths must use
one canonical spelling, every recorded file must have one distribution owner,
and each RECORD must include itself. It preserves package data even when its
filename matches installer cache metadata.

Inspect `build/console/hosting-receipt.json` before deployment. Hosting blocks
removals and replacements. Initial bootstrap creates the hosting stack; the SDK
reviewed path remains restricted to supported existing application stacks.

The planner validates resolved parameter constraints, including retained
parameter values, before staging a template or creating a change set. It writes
an atomic, flushed preparation record under `build/console/prepared-operations`
before `CreateChangeSet`, with the exact stack, change-set name, client token,
executor and request digest. The same record retains the actual create response,
provider error response and observed preview. A lost response or rejected request
requires inspection of that exact recorded operation; neither automatically
authorizes replay or proves absence.

After the first deployment yields the CloudFront URL, prepare and deploy a second
hosting receipt with `plan --callback-origin https://DISTRIBUTION.cloudfront.net`,
then run `configure`. This registers the exact OAuth callback through a reviewed
stack update, creates the bounded reference target, publishes nonsecret runtime
configuration, and uploads the UI. No passwords or AWS credentials enter the web
bundle. Cognito accounts require explicit administrator-assigned scopes and roles.

```sh
uv run python apps/console/infra/tools/account.py --account ACCOUNT_ID \
  --outputs build/console/outputs.json --username console-owner --group operator \
  --scope application:reference --scope environment:reference \
  --credentials /private/path/owner-credentials.json
```

This account tool suppresses invitations and stores a generated password in a
local file with mode `0600`. Deliver credentials privately. The five persona
groups (`console-admin`, `console-builder`, `console-operator`,
`console-identity-admin` and `console-superuser`) have separate permissions.
Browser sign-in does not grant private package-registry credentials.

### Use an existing Cognito pool

Run `shared_identity.py` in the pool's region. It creates a dedicated public AIGP
client and the `aigp/console` resource scope in a separate stack. It creates no
groups: the personas are the live `console-*` groups, and their actions come from
the one role table, `apps/console/infra/config/roles.json`.
It does not manage or update the existing pool, clients, schema, triggers, users,
or memberships. Its receipt records existing pool/client configuration and
checks that it remains unchanged before and after deployment.

```sh
uv run python apps/console/infra/tools/shared_identity.py plan --account ACCOUNT_ID \
  --region POOL_REGION --user-pool-id EXISTING_POOL_ID \
  --callback-origin https://DISTRIBUTION.cloudfront.net --admin-group Admin
uv run python apps/console/infra/tools/shared_identity.py deploy --account ACCOUNT_ID \
  --region POOL_REGION
uv run python apps/console/infra/tools/host.py plan --account ACCOUNT_ID --stack STACK_NAME \
  --callback-origin https://DISTRIBUTION.cloudfront.net \
  --identity-config build/console/shared-identity-config.json
uv run python apps/console/infra/tools/host.py deploy --account ACCOUNT_ID --stack STACK_NAME
uv run python apps/console/infra/tools/host.py configure --account ACCOUNT_ID --stack STACK_NAME
```

`--admin-group` is optional and explicit: the named existing group receives the
Administrator actions (`governance:*`, `control:*`, `retention:manage`) only in
`application:reference` and `environment:reference`. Other users need an
assigned persona group: `console-admin` (Control), `console-builder` (Build),
`console-operator` (Execute), `console-identity-admin` (Owner (platform)) or
`console-superuser` (Super user). Verified groups are mapped to server-owned action/scope
pairs after exact issuer, client, access-token and OAuth-scope checks. A role in
one resource scope cannot grant its actions in another role's scope.
No custom user attributes or global pre-token trigger are needed.

> **Target design (plan CON-1, CTL-2):** the five personas (Owner (platform), Control,
> Build, Execute, Super user) gain `spoke-*` groups on the same existing AIGP pool (`us-west-2_EXAMPLE11`);
> no new pool. See [platform planes](../../docs/platform-planes.html) and
> [the plan](../../docs/ROADMAP.md).

Users of the selected pool sign in with that pool's credentials. Tokens issued
for another application client cannot call AIGP. The deployment receipt identifies
the current trusted issuer and client; a retained pool is not evidence of trust.
Later hosting plans preserve selected identity parameters unless an explicit
new identity configuration is supplied.
Shared-pool account provisioning requires an email username and the selected
group's exact configured scope set; it never edits an existing user's password.
Hosted validation provisions and removes its temporary accounts in the pool's
region, independently of the Console hosting region.

For an AIGP-owned pool, supply `CreateCognito=true` and
`UseExternalIdentity=false` in the reviewed identity configuration. Include
explicit role/action and group/scope mappings; the planner preserves them.
Keep workload identity separate: `application-service-binding.yaml` creates
a distinct client-credentials-only client, a versioned encrypted credential
reference and dedicated application accounting/observation tables. Its client
does not support browser callbacks or password/SRP/custom authentication.

For web-only changes (T1.7), commit the UI changes, run `build_bundle.py --web-only`, and
then `host.py web --environment np --account ACCOUNT_ID --stack STACK`. It updates no stack: it
uploads the assets, a content-addressed copy of `index.html` under `releases/<digest>/`, then
`index.html` last, invalidates CloudFront, writes `web-publish-receipt.json` (old and new
digest) and records the web digest in the live-state register (`web.console`). It refuses
backend or infrastructure changes (it reuses the verified Lambda asset) and a screen that
calls a `/v1` route the API contract lacks. `host.py web-rollback` (same arguments) serves the
previous `index.html` again. Run-time UI state (greyed buttons, toggles) comes from the API or
the signed head, never from the build.

### Shared pool snapshot and drift test

The shared us-west-2 pool has no stack. `identity_snapshot.py` reads it (Describe,
List and Get calls only) and compares per-item digests with the environment's committed
baseline, `[live_runner] identity_snapshot` of its data file (np:
`infra/config/shared-identity-snapshot.json`); `snapshot` writes that file. Pool, MFA, domain, resource servers,
`console-*` groups, the claims Lambda and its role are blocking; users,
memberships and other demos' clients are report-only. Refreshing the committed
snapshot is an owner action. Teardown plans subtract
`infra/config/shared-identity-do-not-delete.json`.

```sh
uv run python apps/console/infra/tools/identity_snapshot.py drift --environment np --account ACCOUNT_ID
uv run python apps/console/infra/tools/identity_snapshot.py snapshot --environment np --account ACCOUNT_ID \
  --full-output /OUTSIDE/THE/REPO/shared-identity-YYYYMMDD
```

### Stack tiers and the np Guard hook

Every template has a lifecycle tier in `infra/stack-tiers.toml` (`data`, `permanent`,
`use-case`, `temporary`), given as the `aigp:lifecycle-tier` stack tag by
`stack_protection.py` (the `host.py` call that applies it at deploy is a follow-up). A `data` stack gets
termination protection and a stack policy that refuses replacing or deleting its data
resources (`stack_protection.py protect`, read back after setting). `guard-hook.yaml`
runs the X-1 guard rules server side on every `aigp-np-*` stack create and update
(not `aigp-np-bootstrap`, not its own stack, never DELETE) and refuses lowering table
deletion protection, PITR, bucket versioning or pool deletion protection. Activate it
in `WARN` first, then `FAIL`; deactivating it is the first teardown step.

```sh
uv run python apps/console/infra/tools/stack_protection.py bundle --output build/guard-hook
```

## Verification and recovery

Local API and architecture tests cover scope isolation, stale plans, unsigned
candidates, idempotency, and unknown worker outcomes. Local browser tests cover
all visible controls, editor validation, failed and expired reviews, server/network
recovery, keyboard navigation, accessibility, and layout at 320px, tablet and
desktop widths. The [UI check inventory](docs/ui-checks.json) lists 106 distinct
inputs, outputs and transitions. Browser results annotate those identifiers so
deterministic error-state evidence and live-service evidence can be reported separately.
The [journey and payload audit](docs/journey-payload-audit.md) extends that inventory
through all declared API operations, nested fields, durable worker commands,
stored state, and evidence. Browser response types and the
[wire inventory](docs/wire-inventory.json) are generated from the API schema.
Local Build testing validates composition; workload certification runs through
the adopter worker. Unsupported modes and reference bindings are rejected.

Hosted validation provisions temporary admin, identity admin, super user, builder, operator and cross-scope accounts,
plus a second operator who approves only while `separation_of_duties` in `production/hardening.toml` is on
(it is off in demo, so the operator approves its own plan). It suppresses invitations, runs every required
case, and deletes those accounts. On np, the journey's hook-up request defaults to the newest succeeded
dev attempt of the approved use case in the live-state register, and is refused when its kit revision
is not the approved kit pin; `AIGP_CONSOLE_HOOKUP_REQUEST_FILE` still overrides it:

```sh
uv run python apps/console/infra/tools/validate_hosted.py --environment np --account ACCOUNT_ID \
  --outputs build/console/outputs.json \
  --owner-credentials /private/path/owner-credentials.json \
  --report /private/path/hosted-test-report.json
```

On np, add `--user-registry`: each temporary user is then a scripted `aigp-np-` user recorded in
live_runner's UserRegistry until its deletion is confirmed. The persona-journey test writes one
`journey-gap` annotation per step, naming each gap once (covered, or its demo-scope list item).

Missing configuration fails immediately. The suite performs real sign-in,
Control activation, worker CI, exact approval, SDK execution, live marker/queue
verification, refresh, and logout. It rejects unsigned requests, development
headers, ID tokens, unassigned scopes, execution before approval, and wrong plan
digests, super user mutations, and reads across a separately authenticated unassigned
scope. An administrator fixture injects expiry into one owned, unapproved review,
records that injection honestly, discards its exact change set, and verifies stale
approval and UI execution are blocked. Token-bearing browser traces are disabled.
The hosted suite also checks every plane and mobile navigation, production
configuration recovery, rejected sign-in, recovery-page navigation, an unusable
refresh token, and builder permissions. Recovery-page checks do not submit an
email request or change existing users' credentials. Positive Control/Build/Execute
actions use the visible UI and confirm their persisted results and worker evidence.

The reference worker (target: `onboarding-agent` starting image) supports only its explicitly bound CI, CD, and reviewed
deployment profiles. Volatile readiness also rechecks the candidate's active
Control binding immediately before execution; a changed governance activation
requires recertification and a new review.

An uncertain running job or failed deployment holds the target lease. Inspect the
saved job, lifecycle evidence, preparation journal, and CloudFormation operation
before recovery; never blindly requeue a running deployment or expire its lease.
Reconcile the exact owned operation, retain failure evidence, and prepare a new
review. The recovery policy deliberately does not promise automatic rollback.
