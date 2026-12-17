# Demo mode and production hardening

AIGP runs with one of two hardening profiles. The **demo** profile keeps every
Build, Control and Execution plane feature. It only lowers the work that a
hardened production service needs and a demo does not: archived data,
immutable and signed artifacts, and release ceremony. The **production**
profile turns all of that back on. One file,
[`production/hardening.toml`](../production/hardening.toml), holds the active
mode and every difference between the two profiles as data. Security checks do
not change between profiles (see [Always on](#always-on-in-both-modes)).

## How to switch

1. Run the switch script:

   ```sh
   production/switch.sh production   # or: production/switch.sh demo
   ```

   It sets the `mode` line in `production/hardening.toml`, checks that the
   profile exists, and writes `production/generated/console.env` (not
   committed) for a local Console.

2. Commit `production/hardening.toml`.

3. Re-run the tests and the local gate. They read the profile on every run:

   ```sh
   uv run --no-sync pytest -q
   python3 tools/local_ci.py --output /absolute/path/to/new/validation-evidence
   ```

4. Redeploy each hosted Console stack. `apps/console/infra/tools/host.py`
   passes the profile's `infra` values as CloudFormation parameters:

   ```sh
   uv run python apps/console/infra/tools/host.py plan --account ACCOUNT_ID --stack STACK_NAME
   uv run python apps/console/infra/tools/host.py deploy --account ACCOUNT_ID --stack STACK_NAME
   ```

   `host.py` deploys only the Console stack. Templates deployed by hand
   (shared services, interceptors, application bindings, the read verifier)
   need the profile values too: `switch.sh` writes them to
   `production/generated/parameters/<template>.txt`; deploy with
   `--parameter-overrides $(cat production/generated/parameters/<template>.txt)`.
   Demo buckets with `Delete` must be emptied before their stack is deleted.

   `host.py` refuses to lower `DataDeletionPolicy` (`Retain`),
   `NamedDataDeletionPolicy` (`RetainExceptOnCreate`),
   `PointInTimeRecovery` (`true`) or `TableDeletionProtection` (`true`) on an
   existing stack (`refuse_protection_downgrade`). Deploy the demo profile to
   a new stack instead. Hand deploys with the override file have no such guard.

5. Restart any local Console with the variables in
   `production/generated/console.env`.

For one run with nothing skipped, without switching, set `AIGP_FULL_TESTS=1`:

```sh
AIGP_FULL_TESTS=1 uv run --no-sync pytest -q
AIGP_FULL_TESTS=1 python3 tools/local_ci.py --output /absolute/path/to/new/validation-evidence
```

## How invasive is the switch?

Small. Code reads the values in the active profile, not the mode name. Core
Build, Control and Execution code has no mode checks.

| Switch point | What it reads |
|---|---|
| `production/hardening.toml` | The active `mode` and the `[profiles.demo]` and `[profiles.production]` tables. |
| `production/switch.sh` | Flips `mode`, validates the profile, writes the local Console env. |
| `conftest.py` | One collection hook that skips the paths in `skip_tests`. |
| `tools/local_ci.py` | One filter on the gate plan that drops the steps in `skip_gate_steps`. |
| `apps/console/infra/tools/host.py` and the Console templates | `host.py` passes the `infra` values to the Console stack; `switch.sh` writes per-template override files for the rest. Templates take them as plain parameters with production defaults and use `!Ref`; there are no mode mappings or conditions. |
| Console extension hooks | The `console` values fill the existing `AIGP_CONSOLE_ONBOARDING_FACTORY` and `AIGP_CONSOLE_APPROVAL_ISSUER` hooks. |

The production profile skips no tests and no gate steps, and its parameter
values match the template defaults.

The only places that check the mode name are the two demo plug-ins:
`aigp_console_api.demo_mode` (approval issuer) and
`aigp_console_api.onboarding.demo` (source verifier). They refuse to load
unless `AIGP_HARDENING_MODE` (set on hosted stacks from the `HardeningMode`
parameter) or, in a source checkout, `production/hardening.toml` says `demo`.

## Adding a toggle

1. Add the value to both `[profiles.demo]` and `[profiles.production]` in
   `production/hardening.toml`. The production value is the hardened one.
2. Reference it once: a test path or gate step goes in the existing lists; an
   infra value becomes a template parameter with the production value as its
   default; a Console value fills an existing extension hook.
3. Add a row to the table below.

Do not add a check on the mode name in plane code.

## What demo mode lowers

For items 1 to 4 and A to E, the way to turn the control back on is the same:
run `production/switch.sh production`, then commit, re-run and redeploy as
shown above. No code change is needed. The last column says what else applies.

| ID | Control | In plain terms | Technically | Why it is off in demo | Risk while off | Turn on |
|---|---|---|---|---|---|---|
| 1 | Production-only tests | Some slow tests check release packaging and repository tidiness, not features. Demo skips them. | `skip_tests` in the demo profile; root `conftest.py` skips these paths: `tests/packaging/`, repository hygiene and product neutrality, `tests/unit/test_local_ci.py`, `test_codeartifact_delivery.py`, `blueprints/testing/tests/unit/test_source_identity.py`, and the Console tests `test_hosting_release_trust.py`, `test_hosting_bundle_portability.py`, `test_console_bundle_versions.py`, `test_runtime_schema_packaging.py`. | Measured: the SDK suite drops from 194 s to 40 s (2,190 passed, 116 skipped). Console: 2,629 passed, 112 skipped. | A packaging, release-trust or naming regression is found only at release time. | Profile value only. |
| 2 | Heavy gate steps | The local gate skips the slowest release steps. | `skip_gate_steps` in the demo profile; `tools/local_ci.py` drops `release-receipts` (immutability of released receipts), `sdk-build` (package build), `detached-signature-verifier` (Go) and `browser-desktop-and-narrow` (Playwright e2e). | Each needs extra toolchains and minutes per run, and none changes plane behaviour. | A broken build, a rewritten receipt or a browser layout fault is found only at release time. | Profile value only. |
| 3 | Contributor ceremony | Routine changes need a short description, not a full evidence report. | [CONTRIBUTING.md](../CONTRIBUTING.md#demo-mode): tests for the changed area only, short pull request text, no evidence labelling outside a release. | Keeps small edits small. | Less review evidence per change. | Written rule; the production rules in the same file apply when the mode is production. |
| 4 | Signed onboarding provenance | Closed (plan WP BLD-3): demo now checks where an application's source came from the same way production does. | Both profiles set `AIGP_CONSOLE_ONBOARDING_FACTORY=aigp_console_api.providers.aws.platform_onboarding:configure`; the profiles' `console` tables differ only by `AIGP_CONSOLE_APPROVAL_ISSUER`. The HMAC demo verifier (`onboarding/demo.py`) is no longer selected and is deleted by SIM-2. For a local Console, `switch.sh` writes the factory into `console.env` only when the `AIGP_CONSOLE_MANIFEST_BUCKET` and `AIGP_CONSOLE_ONBOARDING_CONFIGURATION_*` reference is exported; otherwise it leaves the hook unset, so onboarding effects answer 503 and the Console still starts. See [Demo onboarding](../blueprints/docs/APPLICATION_ONBOARDING.md#demo-onboarding). | Not off. | None beyond production. | Already on in both profiles. |
| A | Retained data | Deleting a demo stack also deletes its data. | `DataDeletionPolicy` (`Delete` in demo, `Retain` in production) sets `DeletionPolicy` on demo-stack tables, buckets and log groups; resources with a fixed physical name use `NamedDataDeletionPolicy` (`Delete` in demo, `RetainExceptOnCreate` in production, so a failed create rolls back cleanly), and their `UpdateReplacePolicy` stays `DataDeletionPolicy`. Cognito user pools and KMS keys stay `Retain`. | Demo stacks are torn down often; retained leftovers cost money and block re-creation. | Stack deletion loses its data. | Profile value, then redeploy. A resource already deleted cannot be restored. |
| B | Point-in-time recovery and versioning | No undo history for demo tables and buckets. | `PointInTimeRecovery = "false"` turns DynamoDB point-in-time recovery off; `BucketVersioning = "Suspended"` suspends S3 versioning. | Demo data is disposable and the history costs storage. | No rollback after a bad write or delete. | Profile values, then redeploy. History starts only from that point. |
| C | Log retention | Demo logs are kept for a week. | `LogRetentionDays = "7"` instead of `"30"` for CloudWatch log groups. | Lower log storage cost. | Less history for investigations. | Profile value, then redeploy. |
| D | Signed deployment approvals | Someone must still approve a deployment. The record of that approval is not signed. | The approve step stays required. The KMS-signed approval proof is replaced by an unsigned digest proof from `aigp_console_api.demo_mode:approval_issuer_factory`, set as `AIGP_CONSOLE_APPROVAL_ISSUER` in the demo profile's `console` table (the template's `ApprovalIssuer` parameter on hosted stacks). | A demo has no approval signing key. | An approval record can be forged by anyone who can write the store. | Profile value, then redeploy. The demo issuer also refuses to load in production mode. |
| E | Historical signed-plan bytes | Contributors may change the stored form of signed plans. | The contributor rule "preserve historical canonical bytes and digests of signed plans" is waived. Runtime digest verification is unchanged. | Avoids compatibility work for plans that no demo keeps. | Plans signed before a model change may no longer verify. | Written rule; the rule in [CONTRIBUTING.md](../CONTRIBUTING.md#contracts-and-evidence) applies again. |
| F | Published SDK release for hosting | The hosted demo Console installs SDK wheels that are KMS-signed but not published to a package repository. | `sdk_release = "signed-candidate"` in the demo `platform` table. `build_bundle.py` (`verified_signed_candidate`) and `host.py configure` verify `publication/release-manifest.json` and its KMS signature against the same pinned SPKI trust anchor, the exact `version.toml` version, a clean source revision and the three wheel hashes. No receipt, attestation, CodeArtifact or `codeartifact-outputs.json`. Production keeps `"published"`. | v24: demo KMS-signs the bundles without the release chain; np has no CodeArtifact pair and no new key is needed. | Nobody outside the operator can install or audit the exact demo SDK from a registry. | Profile value, then publish a release and rebuild the bundle. |

Not a toggle:

| ID | Change | Notes |
|---|---|---|
| 5 | 48 unused compatibility facades and 6 unreferenced Console definitions were deleted. | Code change. Restore with `production/restore.sh --with-compat-facades` (see [production/](../production/README.md)). |

## Always on in both modes

- Secret scan (Gitleaks), lint and lock checks.
- Credential-free gate environment.
- Authorization, Cedar and policy checks.
- Account and Region guards, and teardown ownership guards.
- The `oidc` auth pin for the hosted Console. A CloudFormation Guard rule file
  exists for it, but no gate step runs Guard files today.
- FinOps budget reservation.
- Gateway interceptors.

## Target demo vs production (plan section 5.8)

The tables above describe today's code. In the target, the demo and production
use the same code, the same AIGP Cognito pool and the same access rules. They
differ only in ten approved relaxations, each one value in both profiles of
`production/hardening.toml` (plan X-2 adds the values):

1. Guardrails off by default (`guardrails_default`).
2. Evaluations off by default (`evaluations_default`).
3. Gateway policy engine `LOG_ONLY` instead of `ENFORCE` (`policy_engine_mode`).
4. IAM analysis advisory findings report-only (`iam_analysis`).
5. Onboarding window 8 h by default instead of 4 h (`onboarding_window_hours`;
   one value, 1 to 8 h per hub, spokes may only shorten it).
6. One shared VPC instead of Agent Island.
7. Shorter retention and demo deletion values.
8. `key_mode` no longer changes the key. Both profiles use one customer-managed
   key per use case with rotation on (decision log, prod option A): the use-case
   key stack (`use-case-key.yaml`) creates it once and every stage shares it.
9. KMS signing of the kit and bundles without the full release chain
   (`release_chain`).
10. The preparer may approve its own test to prod promotion, and the approval
   records `off (demo)` (`separation_of_duties`; owner 12 Dec, #821).

The `platform` table of each profile holds these values today. Plane code
reads them by name through `platform_profile` in
`apps/console/infra/tools/host.py`, which fails closed on a missing or unknown
value; the readers named in the plan (CTL-5, CTL-9, BLD-1, EXE-1) consume them
in their own packages.

Edition switches (owner decision 2026-11-11): the Control plane owns them. `probe_kit.py hub-publish` signs the
selected profile into the Control bundle's `edition` (`host.edition_seed`: `key_mode` and every parameter in
`host.EDITION_PARAMETERS`, such as `DataDeletionPolicy`, `LogRetentionDays`, `OnboardingWindowHours` and
`IamAnalysis`). `host.py stack-step` and `probe_kit.py hookup-request` read them from the verified bundle head only;
`np.toml` and the kit never repeat one, and `test_edition_owner.py` lists every remaining reader of this file. Only
the Console stack (it hosts the publisher, so it deploys before any bundle) still takes them from this file, except
`IamAnalysis` and `OnboardingWindowHours`: `host.py up` passes those to the Console Lambda from the verified bundle head
(`Hosting.console_edition`); before the first hub publish the Lambda blocks IAM findings and refuses stage windows.

| Value | Demo | Production | Read by |
|---|---|---|---|
| `policy_engine_mode` | `LOG_ONLY` | `ENFORCE` | The AIGP demo Gateway policy engine (X-2), CTL-5 |
| `guardrails_default` | `off` | `on` | CTL-9, EXE-2 |
| `iam_analysis` | `report` (advisory findings only) | `block` | BLD-1, BLD-4, EXE-1; the deploy preflight (missing context in a block-mode family, DR13) |
| `evaluations_default` | `off` | `on` | BLD-2; the AIGP agents' evals (the hub head's `AigpAgentsEvaluations` edition switch, seeded from this value at hub publish; the runner reads it from the verified hub head, not from `console.yaml` or an env var, T10.4) |
| `onboarding_window_hours` | `8` | `4` (1 to 8) | EXE-1 |
| `key_mode` | `per_use_case` | `per_purpose` (historic name) | BLD-1 (the Control bundle's `edition.key_mode`, which probe_kit.py passes to the kit generator, recorded in the signed kit), CTL-6. Both: the one use-case key of `use-case-key.yaml`, rotation on |
| `model_fault_injection` | `on` (Try the agent may request the hub's fallback drill alias: the Gateway's primary attempt fails and its native fallback answers; acceptance E5) | `off` (the Console refuses the fault, `probe_kit.py` refuses a hub with a fallback drill, and the agent has no drill alias) | EXE-2 rule R4; `try_agent_routes.py`, `probe_kit.py hub-publish`, `hookup-request`, `use-case-bundle` |
| `report_live_reads` | `skip` (a deploy's preflight and verify skip a wiring stage whose every family only reports; `host.py agentcore-wiring` and `control-delivery` still read everything) | `run` | DR35; `host.py` (`Hosting.skips_report_reads`, `wiring_preflight.report_only`) |
| `use_case_approvers` | `1` (the Admin who prepared a use-case version may approve it; the record says `single-approver (demo)`; owner 2026-12-07) | `2` (two distinct Admins; an unreadable value also means 2) | T8.5; `use_case_registry.required_approvers` |
| `separation_of_duties` | `false` (one person may approve their own plan, review, hook-up, release or Gateway operation; the approval records `separation_of_duties: "off (demo)"`; owner 2026-12-12) | `true` (the preparer never approves; a missing or unreadable value also means `true`) | `demo_mode.separation_of_duties_off`: `onboarding/service.py`, `work.py`, `onboarding/hookup_flow.py`, `durable_routes.py`, `qualification.py`, `gateway_operator_routes.py` |

Everything else is the same in both: identity, scopes, signing, the deployment
gate, the five budget levels (account, LoB, use case, agent, session), the
Gateway path for every model, tool and agent-to-agent call, tracing, the
catalog, separation of duties (in production; demo turns it off with `separation_of_duties` and `use_case_approvers` above), permission boundaries, the Contradiction Check
gate and the evidence-first approval. Any other demo shortcut is a defect.

Measured against that list, today's rows 4 (HMAC onboarding provenance) and D
(unsigned approval proof) are defects to fix: the target signs with KMS in the
demo on the production path. Optional row 6 (the fixed 20-minute window)
becomes the one configurable window. Optional row 7 becomes mandatory: the
Gateway path is on in both. Optional row 11: retrieval becomes a Gateway tool.
Optional row 1: the target durable backend is Step Functions (plan EXE-9), with
Temporal Cloud and self-run Temporal on the roadmap. Rows 1 to 3 and E are
contributor-process rules, not runtime relaxations. Row A falls under
relaxation 7.

See [platform planes](platform-planes.html) and
[the plan](ROADMAP.md).

## Optional capabilities and blueprints

A demo can also leave some capabilities off. Some are already optional. Others
are enforced by code today. The table is ordered by how much a demo gains.

How selection works:

- **SDK capabilities.** `agentic_harness.core.profiles.build_profile(...)`
  always adds the six required capabilities (`contracts`, `config`,
  `identity`, `observability`, `context`, `prompts`) and then every
  `package_requires` and `profile_requires` dependency of what you select.
  `integrates_with` is never pulled in.
- **Console.** Native integrations start only when their factory parameter is
  set. `OnboardingFactory`, `TemporalFactory`, `FinOpsFactory` and
  `TelemetryFactory` all default to empty in
  `apps/console/infra/templates/console.yaml`.

| # | Capability | In plain terms | Current state and evidence | Suggested demo default | Change needed |
|---|---|---|---|---|---|
| 1 | Reliable execution (`durable`, Temporal) | Lets a long run resume after a crash. | **Optional.** `durable` has `required=False` (`sdk/runtime/src/agentic_harness/core/capabilities.py`). No other capability pulls it in; the `stateful` group selects it. The default backend is `inprocess` (`execution/durable/config.py:14`). `temporalio` is only in the `temporal` and `full` extras (`sdk/runtime/pyproject.toml:38`). Console: native Temporal reads start only when `AIGP_CONSOLE_TEMPORAL_FACTORY` is set (`temporal_connections.py:155-157`); the template default is empty. `temporalio` is imported only inside the native adapters (`temporal_providers.py`, `temporal_connections.py`). Onboarding, coordination and Execute code do not import the Temporal modules. | Off, or `inprocess`. | None in AIGP. The read-only Temporal routes are still registered (`main.py:178-180`) and the section stays in the Console Operate navigation (`EnterpriseNavigation.tsx:14`). A consumer whose own config selects Temporal must change that config. |
| 2 | Console hosting from a signed, published SDK release | The hosted Console only installs SDK packages that were signed and published to a package repository. | **Enforced in production.** `apps/console/infra/tools/build_bundle.py` `verified_release` checks the release receipt, the attestation and the KMS signature against a pinned public key. `host.py configure` (`published_release_configuration`) also needs `build/release/codeartifact-outputs.json` for the same account and Region. Demo uses the KMS-signed candidate instead (item F). | KMS-signed candidate wheels (item F). | Profile value `sdk_release`. |
| 3 | CodeArtifact publication | A private package repository for SDK releases. | **Optional to publish** (`blueprints/release/codeartifact-publication.toml`: `publication_enabled = false`). **Enforced for hosting** through row 2. | Off. | Comes with the row 2 change. |
| 4 | Signed release publication, receipts and attestations | Proof of what was released and who signed it. | **Optional for development**: the `release-receipts` gate step and the release tests are production-only (items 1 and 2). **Enforced for hosting** through row 2 (`sdk/testing/src/agentic_harness_testing/publication`). | Off. | Comes with the row 2 change. |
| 5 | Native onboarding coordination, acceptance and non-acceptance | Owner-side checks that an onboarded application was accepted by the real provider. | **Optional as a whole**: built only when the platform onboarding configuration declares `application_adapters` (`providers/aws/platform_onboarding.py:341`), and only when `OnboardingFactory` is set. **All-or-nothing** after that: `ApprovedApplicationComposition` always builds the coordination owner and service (`providers/aws/application_onboarding.py:476-477`). | Off, or the demo onboarding factory (item 4). | Code, if a demo needs native adapters without coordination: a flag on the composition to skip the owner. |
| 6 | Coordination freshness windows | How long an owner observation stays valid. | **Enforced.** Fixed at 20 minutes (`onboarding/workflow_windows.py:7`), checked in `coordination_contracts.py` and `providers/aws/coordination_owner.py`. | No change needed. | None. It only matters when row 5 is on. |
| 7 | Invocation stack (`inference`, `routing`) | Model calls through the gateway and router. | **Optional**, but selecting `inference` also brings in `routing`, `gateway`, `registry`, `cache`, `finops`, `health`, `guardrails` and `policies`. `routing` lists `health`, `cache`, `finops` and `guardrails` in `profile_requires` (`capabilities.py`, routing entry). | On. | Code, if a demo wants plain inference: move `health`, `cache` and `finops` from `profile_requires` to `integrates_with` for `routing`. |
| 8 | Health fleet and CloudTrail health detection | Alarms when the agent fleet or its control plane changes. | **Optional.** `health` has `required=False`. `CloudTrailHealthDetectionDeploymentSpec` and `CloudTrailAthenaDeploymentSpec` have an `enabled` flag and default to `None` on the observability spec (`sdk/delivery/src/agentic_harness_delivery/deployment/observability.py:332-437`). Pulled in by row 7. | Off, unless row 7 is on. | None. |
| 9 | Release evaluation (`evaluation`, `ci`, `cd`) | Quality checks that gate a release. | **Optional.** `required=False`, but `ci` needs `evaluation` (`package_requires`) and `cd` needs `ci`, `deployment`, `evaluation`, `health`, `identity`, `observability` and `policies` (`profile_requires`). | Off for a demo without a pipeline. | None. |
| 10 | Human review (`hitl`) | A person approves a step. | **Optional.** `required=False`; it integrates with `durable` but does not require it. | On if the demo shows approvals. | None. |
| 11 | Retrieval and memory (`rag`, `memory`) | Search over documents and remembered context. | **Optional.** `required=False`. `memory` comes with `agentcore_runtime` and the `stateful` group. | On only if the demo uses it. | None. |
| 12 | FinOps ledger in the Console | Shows money spent. | **Optional.** The ledger read adapter starts only when `FinOpsFactory` is set (empty by default). Budget reservation in the gateway stays on (see [Always on](#always-on-in-both-modes)). | Off. | None. |

Teardown sweepers (about 3,800 lines in
`sdk/delivery/src/agentic_harness_delivery/deployment/teardown.py` and
`cleanup/`) are not listed. They are the ownership guard that makes demo
teardown safe, so they stay on.

## Remaining for production (as of 14 Dec)

Every item still open before production, in one list. Hours and status come
from the plan; switch names come from the repo.

### Prod waves P0 to P3

The per-package status and hours are in the plan's
[production-readiness status (11 Dec)](ROADMAP.md)
table. Work hours per wave:

- **P0 hardening base, 5.75 to 13.25 h.** Shared identity pool under IaC, the
  simplification start (SIM-1, SIM-2, SIM-3), T9.3 (the last two preflight
  families block), the #612 and #296 re-lands, the cfn-guard files, and the
  production-profile batch.
- **P1 request and lifecycle, 2.75 to 7.25 h.** Retry safety, the EXE-8 and
  SIM-5 re-lands (Agent Island, the AIGP agents on AgentCore Runtime through
  the Gateway), the full Console polish (CON-2 part 2), and flow-as-data
  (below).
- **P2 scale and evidence, 3 to 8 h.** Budget slices and the async projection
  (EXE-7), control health over time (CTL-10), online evals and CUR 2.0
  (OBS-2), teardown and facades (SIM-4).
- **P3 acceptance, 2 to 4.5 h.** The production profile on np through three
  stages, final clean-up (X-7 PR 2) and the production milestone run (X-9).
- **Total: 13.5 to 33 h.**

### Flow-as-data (parked 12 Dec, wave P1)

Goal: change the Console's UI order or a journey's steps without an API
deploy.

- Each journey's steps and allowed transitions become a signed Control bundle
  value.
- The API enforces the transitions from that value, and the UI renders from it.
- A fixed set of guardrail transitions stays in code (approval, separation of
  duties, signing). No definition can remove them.
- First step: a half-day spike to map today's state machines.

### Production-only items already decided

Each one is a value in `production/hardening.toml` or an edition rule, so the
production profile turns it on:

- **Separation of duties.** `separation_of_duties` in `[profiles.*.platform]`:
  `false` in demo, must be `true` in production (a missing or unreadable value
  means `true`).
- **Durable backend for cancel and drain (gaps 61 and 62).** Edition parameter
  `HardeningMode`: the `flow-cancel-drain` rule in
  `apps/console/infra/tools/np_acceptance.py` is production only, and
  `durable_routes.py` answers `DURABLE_NOT_AVAILABLE_IN_PROFILE` otherwise.
- **Tool rate-limit temporal policy for policy-session (DR38).** Edition
  parameter `HardeningMode`: the `policy-session` rule in `np_acceptance.py` is
  production only.
- **Guardrails on by default.** `guardrails_default` (`"off"` in demo, `"on"`
  in production), read as the edition value `GuardrailsDefault`.
- **Current Cognito groups on mutations (#296).** No config key yet: HOLD PR
  #296 is not merged and is re-landed fresh in P0.
- **Console-siblings skew check blocks in production (#857).** The
  `console_siblings` family in
  `apps/console/infra/iam-catalog/preflight-modes.yaml`:
  `{mode: report, block_when: {HardeningMode: production}}`.
- **Approval issuer.** `AIGP_CONSOLE_APPROVAL_ISSUER` in
  `[profiles.*.console]`: demo loads `demo_mode:approval_issuer_factory`
  (`issuer:aigp-demo-unsigned`); production loads
  `reference:approval_issuer_factory`, a signed KMS approval.

### API gaps left after 12 Dec

- **ARN existence check.** `POST /v1/control/arn-checks`
  (`control_bundle_routes.py`) reads only the types in `CHECKED_TYPES`. S3,
  DynamoDB, AgentCore Gateway, Memory and Runtime, and Guardrails ARNs report
  "not checked" because the Console role has no read grant for them.
- **Invalid and missing model ids.** The ARN check tells them apart: a missing
  model is `missing` (`ResourceNotFoundException`); any other AWS error, such
  as an invalid id, is `not-checked` with the AWS error as the reason.
- **Watch item: Token Vault cached-token `insufficient_scope`.** A cached token
  can be refused with `insufficient_scope`. It is watched, not fixed.

### Rolled on np on 14 Dec, or not

- np sibling stacks rolled to current code on 14 Dec: yes. np-hookup, np-test-call, np-provisioning, np-gateway-operator and np-gw-interceptors are UPDATE_COMPLETE on the main b26e5f80 artifacts. The operator stack replaced FindingInvokePermission once (#870, owner approved). Smoke and helper-agents pass. The last full acceptance run (r6-a) had 14 PASS and 3 N/A; its one FAIL, the policy_drafting tool budget, is fixed by #869 and passed on rerun (r6-b).
