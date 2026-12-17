# Deploy readiness

![Deploy readiness: CI, preflight and post-deploy verify](deploy-readiness.png)

Source: [deploy-readiness.drawio](deploy-readiness.drawio). Exports:
[SVG](deploy-readiness.svg), [PNG](deploy-readiness.png). Edit the `.drawio`
file, then export again with draw.io (border 10; PNG at scale 1.5).

A change gets to an AWS account only after three tiers of checks. Tier 1 runs
on the local machine and makes no AWS calls. Tier 2 runs live and read-only,
immediately before execute. Tier 3 runs after execute, on the deployed state.
The facts on this page come from the code on `main`; each section names its
source files.

## Tier 1: CI (hermetic local gate)

`uv run python tools/local_ci.py` is the one local gate
([`tools/local_ci.py`](../../tools/local_ci.py)). With `--changed-since
origin/main` it runs only the affected steps and records the steps it did not
run. These tests make the deploy-readiness checks of tier 1:

| Check | What it proves | Source |
| --- | --- | --- |
| Resource-type gate | Each grant names an ARN for every resource type its action lists, or has a reviewed exception. Each deploying role allows every action its resource types need | [`test_iam_resource_types.py`](../../tests/unit/test_iam_resource_types.py), [`test_deploy_coverage.py`](../../tests/unit/test_deploy_coverage.py) |
| Context completeness | The preflight simulations carry every condition key that the np policies test | [`test_np_batch_1_rehearsal.py`](../../apps/console/api/tests/test_np_batch_1_rehearsal.py) |
| Handler environment completeness | Every name that a handler reads, directly or indirectly, is set in its template | [`test_wiring_ci.py`](../../apps/console/api/tests/test_wiring_ci.py) |
| Draft-04 validators | Every AppConfig validator is valid JSON Schema draft-04 | [`test_wiring_ci.py`](../../apps/console/api/tests/test_wiring_ci.py) |
| ASL to handler contract | Every report field that the hook-up flow ASL reads, the handler of the same revision returns. The ASL puts an approval read before each write | [`test_hookup_flow.py`](../../apps/console/api/tests/test_hookup_flow.py), [`test_hookup_flow_asl.py`](../../apps/console/api/tests/test_hookup_flow_asl.py) |
| Lambda version rules | No template can replace an `AWS::Lambda::Version` without a change to its function | [`test_lambda_version_coupling.py`](../../tests/unit/test_lambda_version_coupling.py) |
| Value owners | Each policy or live value has one owner; a new copy fails (ratchet baseline) | [`test_value_owners.py`](../../tests/unit/test_value_owners.py) |

## Tier 2: preflight (live, read-only, before execute)

Tier 2 runs as the `aigp-np-live-check` role. It does not write.

Runner checks come first
([`live_runner.py`](../../apps/console/infra/tools/live_runner.py)).
`doctor` runs before any AWS call: the AWS profile, its credential_process
source, the session named in the optional local credential hints, the kit sibling, a bundle built from HEAD, Playwright and the release
public key. `preflight` checks that the caller is the live-check role (never
Admin), the account and Region, the credential lifetime, disk, DNS, tool
versions, a clean checkout and identity drift. `host.py` runs the runner
preflight for `stack-step`, `roll-artifact`, `approved-configuration` and the
two wiring stages.

Then [`deploy_preflight.py`](../../apps/console/infra/tools/deploy_preflight.py)
runs two layers:

1. Layer 2, offline, before a change set exists: `rules` (the template `Rules`
   hold for the resolved parameters) and `requirements` (each resource type has
   a resource-requirements entry). If layer 2 fails, no live call is made.
2. Layer 3, live, on the resources of the change set: `role`, `simulate`
   (`iam:SimulatePrincipalPolicy` on the real role and ARNs, with the
   permissions boundary and the key policies), `companions`, `gateway_role`,
   `runtime_roles`, `budget_backstop` (only when the template has a Budgets
   action), `quotas`, `lambda_concurrency`, `models`, `references`,
   `fixed_names` and `role_drift`.

`host.py` adds the [`wiring_preflight.py`](../../apps/console/infra/tools/wiring_preflight.py)
stages that read the planned stack: `control_delivery` and `agentcore_wiring`.

With `--calibrate`, a simulated denial for which CloudTrail shows a successful
call by the same role in the last 7 days becomes kind `simulator_gap`. It
still blocks, because the simulator input needs a fix, not the role.

### Block and report modes

[`preflight-modes.yaml`](../../apps/console/infra/iam-catalog/preflight-modes.yaml)
sets the mode of each family. A `block` family refuses the deploy. A `report`
family lists its finding in the result and does not block.

| Mode | Families |
| --- | --- |
| block | `rules`, `requirements`, `role`, `simulate`, `gateway_role`, `quotas`, `lambda_concurrency`, `models`, `references`, `fixed_names`, `role_drift` |
| report | `runtime_roles`, `companions`, `control_delivery`, `agentcore_wiring`, `budget_backstop` |

A new family starts as `report`. Missing context (`MissingContextValues`) is
always `report`. A `block` family needs a calibration receipt: a repository
path or a committed `sha256:` receipt digest.
[`test_deploy_preflight.py`](../../apps/console/api/tests/test_deploy_preflight.py)
refuses `block` without one. `host.py control-delivery` or
`host.py agentcore-wiring` alone fails on any finding.

## Tier 3: post-deploy verify

After execute, `host.py` does these steps
([`host.py`](../../apps/console/infra/tools/host.py)):

1. Read back the stack. The status must end in `_COMPLETE` without `ROLLBACK`,
   and the applied parameters must equal the planned values.
2. Publish the outputs to SSM and record the stack (template digest and Changes
   digest) in the live-state register.
3. Run `verify_or_exit`: each wiring stage that reads the stack, on the
   deployed state. A finding in a `block` family exits with code 3 and names
   the hop. The change set stays applied. A `report` family prints only
   `REPORT` lines.
4. For `roll-artifact`, check that each Lambda coded from the Console artifact
   reports the artifact `CodeSha256`.
5. Write the receipt.

## Which deploy paths run which tier

All paths need tier 1 on the commit first.

| Path | Tier 2 | Tier 3 |
| --- | --- | --- |
| `host.py plan-deploy` | Runner preflight and layer 2 only (no change set); prints the steps to run | None (read-only) |
| `host.py stack-step` | Runner preflight, layer 2, then `unchanged` (stop) when the fingerprint equals the receipt; otherwise change set, layer 3 with the wiring stages that read the stack. Layer 3 runs again on the approved run | Read-back, SSM, register, wiring verify, receipt |
| `host.py roll-artifact` | Runner preflight. A Console code-only change is one approved alias move (`np-console-code`, no stack update); a Console template change stops and names `up`. Each step coded from the Console Lambda artifact runs as a `stack-step`. It stops if a downstream step still names the old versions | As `stack-step`, then `CodeSha256` of each coded Lambda and of each `live` alias |
| `host.py up` | Layers 2 and 3 for each stack in `create_plan`; a failure raises `PreflightRefused` and nothing executes | Wiring verify on the identity and Console stacks |
| `probe_kit.py hookup-request` (kit build) | Layers 2 and 3 once per kit stage, as that stage's role on that stage's stack, with every resource an Add, before any upload. `live-preflight-<seq>-<stage>.json` is pinned per stage, and the hook-up flow (Step Functions) refuses a run without it or with another stage's stack or role | Done by the hook-up flow (read-back and test call) |

## Owner flow and the approval digest

For each change set the owner flow is plan, review, approve digest, execute,
verify:

1. Plan: `host.py stack-step` runs layer 2, creates the change set and runs
   layer 3. It prints `changes_digest` and `preflight_digest`.
2. Review: the owner reads the change list, the preflight result (failures and
   reports) and `lowers_data_protection`.
3. Approve digest: the owner passes `--approved-digest`. `approval_digest`
   is the SHA-256 of `{changes: <Changes digest>, preflight: <preflight
   digest>}`. A failing preflight has no preflight digest, so no digest can be
   approved.
4. Execute: layer 3 runs again. The approval must equal the new digest, so a
   change set approved on another, a failing or a missing preflight is
   refused. `execute_plan` also checks the account, Region, executor, expiry
   and that the Changes did not change.
5. Verify: tier 3.

`host.py up` binds a smaller digest: the owner approves the Changes digest of
each stack (`--approvals`, a map of stack name to digest). The preflight runs
in `create_plan` and fails closed, and its result goes into the receipt, but
the preflight digest is not part of the approval.

## Skip what did not change: the deploy planner

In plain words: before anything runs, a read-only command works out which
steps have something new to deploy. A step with nothing new is skipped before
a change set exists, so it needs no review and no approval. When the planner
cannot prove that a step is unchanged, the step runs.

`host.py plan-deploy --environment np --account <np> --region us-west-2
--stack aigp-np-console --inputs build/live/batch-1/stack-inputs.json
[--bootstrap-receipt ...]`
(DR24 A4, PR #401) runs as `aigp-np-live-check` and makes no change:

1. For the last np.toml step of each stack, in file order (dependency order),
   it runs `stack_step(plan_only=True)`. That computes `step_fingerprint`: the
   SHA-256 of the template, the resolved parameters and, for a step coded from
   the Console Lambda artifact, the artifact digest from the live-state
   register.
2. It compares the fingerprint with the last applied receipt
   `build/live/stack-steps/<step>.json`.
3. A step with an equal fingerprint still runs when a step it reads outputs
   from runs (for example the final steps read the interceptor outputs), or,
   for the approved-configuration step, when the approved content differs from
   the pin.
4. It prints the ordered list of steps to run (`run`) and the reason for each.

The same check runs inside `host.py stack-step` (DR24 C3): when the fingerprint
equals the receipt, the step returns `unchanged` before any change set. The
receipt must be intact (`receipt_digest`), the stack ID must be the same, the
stack must be settled with no rollback, and the stack must not have been
updated after the receipt. `host.py approved-configuration` returns `unchanged`
and uploads nothing when the pinned object has the same content; it reads the
pinned object back through the interceptors' own loader and leaves
`source_revision` out of the comparison.

Fail closed: no receipt, a tampered receipt, an error, an unreadable pin or a
changed upstream step all mean "run". The Gateway templates take no
`SourceRevision` (T1.3), so a commit that changes no Gateway input leaves
role-final and foundation-final unchanged; the comparison runs before any
preflight or change set.

## What a roll is

In plain words: a roll points a stack's Lambda functions at a newly built
Console code package (the Console Lambda artifact). The Gateway functions
(interceptors) keep numbered versions behind a `live` alias (T1.4), so for
them a roll publishes new numbers and moves the alias; the Gateway names the
alias and calls the new code on its next call, with no later step. The
hook-up flow has no numbered versions, so its roll takes effect at its next
run. A roll is for code changes only. A change to the approved configuration
alone is not a roll: it is one `host.py approved-configuration` run, with no
stack deploy.

`host.py roll-artifact --environment np --inputs build/live/batch-1/stack-inputs.json
--approvals build/live/batch-1/approved-digests.json` re-points every stack
step coded from the Console Lambda artifact at the artifact the live-state
register records (written by the Console `up`). Each stack is one approved
change set, as a `stack-step`; a stack already on that artifact is skipped.

| Roll | Stack | What changes | When it takes effect |
| --- | --- | --- | --- |
| Console code roll (S25) | `aigp-np-console`, no stack update | `roll-artifact` (and `round`) first uploads the bundle's Console zip. If the deployed Console template is the one this checkout plans, it plans step `np-console-code`: the API, worker and outbox get the new code, the `SourceRevision` their environment names, a new version and their `live` alias moved to it. The claims trigger gets the new code (Cognito calls `$LATEST`). It applies only on that plan's approved digest, then records `artifacts.console-lambda`. A template change stops and names `host.py up` | At the next call: the HTTP API, the SQS and stream mappings, the EventBridge rules and their permissions name `<function>:live`. The next `up` sets the stack parameters to the same zip |
| Interceptor roll | `aigp-np-gw-interceptors` | Each of the 4 functions (Request, Response, Observation, Reconcile) gets the new code and a new numbered version, for example `:12` → `:13`, and its `live` alias moves to it (T1.4). The old versions are kept. The Gateway, the EventBridge rules, the SQS mapping and the Lambda resource permissions name the alias, so they do not change | At the next call: the Gateway names `<function>:live`. The Gateway role may call every qualifier (`<function>:*`, DR35), so `np-gw-role-final` and `np-gw-foundation-final` are unchanged |
| Hook-up roll | `aigp-np-hookup` | The Step Functions flow, its task Lambda and the flow and task roles move to the same artifact (np 2026-11-13: the change set modified `FlowRole`, `HookupFlow`, `TaskFunction` and `TaskRole`, with no replacement) | At the next hook-up run. There are no numbered versions |

When a roll is needed: after DR24, only when the code changes (a new
`CodeSha256`); `plan-deploy` lists it. A configuration-only change needs no
roll (0 stack deploys). At the end `roll-artifact` checks that every Lambda
coded from the artifact, in the Console stack and in the rolled stacks,
reports the artifact `CodeSha256`. It stops and names a final step whose
parameters still differ from the interceptor outputs: only the one-time switch
of `np-gw-foundation-final` from a numeric version to the aliases (T1.4).

Live np, 2026-11-13: the interceptors went from `:12` to `:13`.

## The deploy chain after DR24

In plain words: a change to the approved configuration alone now needs no
stack deploy. One command publishes the new pin, the Gateway functions pick it
up within one poll, and the outbox rebuilds the Gateway head once. Only a code
change still rolls stacks, and only the stacks whose code changed.

| Change | Before DR24 | After DR24 (PRs #398, #401, #405) |
| --- | --- | --- |
| Approved configuration only | 6 steps: Console `up`, `approved-configuration --replace-approved-configuration`, `roll-artifact` (interceptors, then hook-up), role-final, foundation-final, Console `up` again | 1 step: `approved-configuration`. Expect 0 stack deploys, 1 AppConfig deployment of the pin, 1 Gateway head write |
| Interceptor code | `roll-artifact`, role-final, foundation-final | `roll-artifact` only: a version is published only when `CodeSha256` changes (DR24 A2) and the `live` alias moves to it (T1.4); no final step |

### One-time rollout order (moving np to the run-time pin)

These steps run once, in this order, to move a deployed np from the stack
parameter pin to the run-time pin. Each step keeps its digest approval and
its preflight.

1. `stack-step np-gw-foundation-final`: adds the `approved-configuration`
   AppConfig environment and profile. Interceptor versions do not change.
2. `approved-configuration --replace-approved-configuration`: serves the first
   pin and records it in the live-state register
   (`artifacts.approved-configuration`). The old interceptors and outbox do
   not read it yet.
3. Console `up` with the new artifact: the outbox now reads the pin;
   `GatewayHeadRebuildRule` finds no change.
4. `stack-inputs --for-step np-gw-interceptors` (it drops the retired
   `ApprovedConfiguration*` keys), then `roll-artifact` (interceptors, then
   hook-up): new versions.
5. `stack-inputs --for-step np-gw-role-final`, then `np-gw-role-final`: the
   Gateway role grants every interceptor version (`<function>:*`, DR35), so it
   is unchanged on a roll.
6. `np-gw-foundation-final`: the Gateway moves to the new versions. No call is
   refused between steps 5 and 6.
7. Config-only proof: change the approved configuration, then run
   `approved-configuration --replace-approved-configuration`. Expect 0 stack
   deploys, 1 AppConfig deployment and 1 head write; then check
   control-delivery hops `3-outbox-env` and `9-versions`.

A
configuration that names a table the deployed interceptor IAM does not grant
is recorded in the register but not served; `approved-configuration` names the
interceptor step to run first, and batch step `np-approved-configuration-pin`
serves it after that step.

## Receipts

- Stack step: `live_runner.write_receipt` writes
  `build/live/stack-steps/<step>.json` (`receipts_dir` in
  [`np.toml`](../../apps/console/infra/config/np.toml)). It is redacted and
  has a `receipt_digest`. It holds the changes, the Changes digest, the
  preflight and its digest, the approved digest, the principal, the
  parameters, the outputs, the stack ID and the `step_fingerprint` that
  `plan-deploy` and the skip compare with.
- `up`: `hosting-receipt.json` and `np-identity-receipt.json` in the bundle,
  with the preflight result.
- Kit build: `live-preflight-<seq>-<stage>.json` per stage with the preflight digest and the kit
  digest.
- Live batches: `live_runner.run_batch` writes one resumable receipt per step
  with a `next_command`. Raw captures go to the np evidence bucket; only the
  redacted receipt stays on disk.

## Planned changes

Both items are in [`ROADMAP.md`](../ROADMAP.md).

- DR13 (partly done): `control_delivery`, `runtime_roles` and `companions`
  block, each with a calibration receipt in
  `apps/console/infra/iam-catalog/calibration/`. `agentcore_wiring` and
  `budget_backstop` stay `report` until their false positives are fixed
  (the causes are in `preflight-modes.yaml`). Missing context blocks in a
  block family under the production profile. The steps in the bootstrap
  window keep their opt-out.
- DR15 (not started): today each np change needs about 6 manual pastes,
  because each step stops for its own digest approval. One driver will plan
  every affected step, show one combined review (all change sets, preflight
  results and digests), take one owner approval for the whole set, and then
  execute in dependency order with post-deploy verify after each step. Each
  safety stays: preflight per step, digest binding, fail closed and receipts.
