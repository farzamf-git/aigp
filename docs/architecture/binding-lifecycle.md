# Gateway binding lifecycle

This page shows how a use case's Gateway binding goes from quarantined to
verified, and how the interceptors use it to admit or refuse a call. The facts
come from `main` on 2026-11-13 (PR #377 and the hook-up flow changes of PRs
#397 and #402 are merged). Each row names the file that holds the fact.

![Gateway binding lifecycle](binding-lifecycle.png)

Sources: [binding-lifecycle.drawio](binding-lifecycle.drawio) (editable),
[binding-lifecycle.svg](binding-lifecycle.svg), [binding-lifecycle.png](binding-lifecycle.png).

## The story

| Role | Real thing |
| --- | --- |
| Inspector | The hook-up read-back step (`hookup_lambda.step_read_back`, `hookup_flow.read_back`) |
| Logbook | The hook-up state table, one binding document per use case and stage |
| Clerk | The Console outbox Lambda (`ControlBundleOutboxFunction`) |
| Noticeboard | The Gateway head document in AppConfig |
| Guards | The Gateway Request and Response interceptors |
| Visitor | An agent call through the Gateway, for example "Try the agent" in the Console |

1. A new agent is installed for a stage. The inspector writes a line in the
   logbook: "not cleared".
2. The inspector checks the installed agent against the plan. If every check
   passes, the inspector changes the line to "cleared". Nobody else can.
3. The clerk reads the logbook and writes "cleared" or "not cleared" for each
   agent on the noticeboard. The clerk does this each time the rules change and
   each time an installation finishes (after PR #377).
4. The guards re-read the noticeboard every 45 s. If the board is older than
   120 s, they do not trust it and turn every visitor away.
5. A visitor whose agent is not "cleared" on the board is turned away.

On 2026-11-12 the clerk never opened the logbook. He copied the old board and
wrote "not cleared" for every new agent. The inspector had cleared the agent,
but the guards still turned it away.

## The technical version

### Resources

| Resource | Name | Source |
| --- | --- | --- |
| Hook-up state machine | `HookupFlow` in stack `aigp-np-hookup`; register `HookupStateMachineArn = "aigp-np-hookup/HookupFlowArn"` | `apps/console/infra/templates/hookup-flow.yaml`, `apps/console/infra/config/np.toml` |
| Hook-up state table | `HookupTable` in `aigp-np-hookup` (pk, sk; SSE-KMS with `PlatformEncryptionKeyArn`); register `HookupApprovalTableName = "aigp-np-hookup/HookupTableName"`, key `HookupTableKeyArn = "aigp-np-gw-key/GatewayKeyArn"` | `hookup-flow.yaml`, `np.toml` |
| Binding document | pk `worker-documents`, sk `gateway-binding:{use_case}:{stage}`; attributes `client_ref`, `state`; field `version` | `hookup_flow.py` (`binding_ref`, `create_quarantined_binding`), `hookup_lambda.py` (`DynamoModelMap(..., kind="worker-documents")`) |
| Outbox | `ControlBundleOutboxFunction`, role `ControlBundleOutboxRole` | `apps/console/infra/templates/console.yaml`, `apps/console/api/src/aigp_console_api/providers/aws/control_bundle_outbox.py` |
| Gateway head | AppConfig application `aigp-np-gw-control`, environment and profile `gateway-head`; register `GatewayAppConfigApplicationId`, `GatewayHeadEnvironmentId`, `GatewayHeadProfileId` from `aigp-np-gw-foundation` | `apps/console/infra/templates/shared-services.yaml`, `np.toml` |
| Head field | `clients[client_id].binding`: `"verified"` or `"quarantined"` (`ClientControl`) | `apps/console/api/src/aigp_console_api/providers/aws/override_reader.py` |
| Interceptors | `RequestFunction`, `ResponseFunction` (and `ReconcileFunction`) of `aigp-np-gw-interceptors` | `apps/console/infra/templates/shared-interceptors.yaml`, `shared_gateway.py` |
| Refresh rule (after PR #377) | `HookupBindingRefreshRule` (condition `HasHookupBindingRefresh`) and `HookupBindingRefreshPermission` | `console.yaml` in PR #377 |

### States

| State | Store | Who writes | Who reads | Meaning |
| --- | --- | --- | --- | --- |
| no record | hook-up table | nobody | `binding_state` reads it as QUARANTINED | The stage is not hooked up |
| `quarantined`, version 1 | hook-up table | `create_quarantined_binding` (`put_once`, so it never overwrites) in `step_read_back` | `read_back`; the outbox (after PR #377) | Created; not yet checked |
| `verified`, version 2 | hook-up table | `read_back` only, with `put_if_version(expected_version=1)` | the outbox (after PR #377); preflight hop `8-binding` | Every live-fact digest matched the plan |
| `quarantined` | Gateway head | the outbox | the interceptors | Every call for this client is refused |
| `verified` | Gateway head | the outbox | the interceptors | The client goes on to the next admission checks |

### Steps

The numbers match the numbered circles in the technical band.

| Step | What happens | Source |
| --- | --- | --- |
| 1 | After the stage stack is complete, the approval check passes, the spoke MCP targets are attached and the rate limits are written, the state machine runs `ReadBack` (Lambda payload `step: read_back`). A failure goes to `ReadBackFailed`, an approval expiry to `AwaitReapprovalReadBack`. | `hookup-flow.yaml` (`ReadBack`) |
| 2 | `step_read_back` first creates the binding as `quarantined` with `client_ref` = the stack output `GatewayClientRef`, or the use case if there is no such output. `read_back` then compares each stack output with `expected_fact_digests`. If one differs, it raises `PreflightFailed` and the binding stays quarantined. If all match, it writes `verified` and version + 1 with a CAS on the old version. A lost CAS raises `PreflightFailed` ("the flow retries"). | `hookup_lambda.py` (`step_read_back`), `hookup_flow.py` (`create_quarantined_binding`, `read_back`), `providers/aws/state.py` (`DynamoModelMap.put_if_version`) |
| 3 | After PR #377: on each head (Console table stream) and on each finished hook-up execution (`HookupBindingRefreshRule`: SUCCEEDED, FAILED, TIMED_OUT, ABORTED), the outbox queries pk `worker-documents`, sk `begins_with gateway-binding:` (consistent read, at most 10 pages). It collects the `client_ref` of each document by state. A client is verified if its client ID or its approved allocation's use case names a `verified` document and names no `quarantined` one (one per stage, so one stage's failed read-back is not outvoted by another stage). With no `AIGP_HOOKUP_STATE_TABLE`, no client is verified. | `control_bundle_outbox.py` in PR #377 (`binding_refs`, `approved_client_binding_refs`, `verified_clients`, `handler`) |
| 4 | Every trigger (a head, a refresh event, a Console stack update) calls `rebuild_gateway_head`. It derives the whole Gateway head again (versions N and N-1, `binding` for each client from that set, Guardrails, budgets) and deploys only if the document changed. There is no partial update path. The deploy uses the zero-bake strategy. | `control_bundle_outbox.py` (`rebuild_gateway_head`, `advance_gateway_head`, `_deploy`), `console.yaml` (`ControlBundlePointerStrategy`, `GatewayHeadRebuildRule`) |
| 5 | The interceptors poll the Gateway head and the overrides through `appconfigdata`. In `_admit`, a missing head entry or a `binding` other than `verified` raises 403 `BINDING_QUARANTINED`. This is the first check after staleness, before Pause, version, Guardrails and the budget hold. The agent M2M client maps to its binding client (`identities`), so it needs no head entry of its own. | `shared_gateway.py` (`_admit`, `_guard`, `_custom_chain`), PR #377 body |

### The hook-up flow around read-back

In plain words: the flow builds or updates a stage's stack, checks that what
was built is what was approved (read-back), fills the stage's Knowledge Base
with the documents Build published (Ingest), then makes one test call and
runs the doctor. If the stack already matches, the flow does not fail: it goes
straight on to the checks. The Knowledge Base step was added because an empty
Knowledge Base passed the doctor on 2026-11-13 and the agent answered "no
documents were included".

The flow's states in order (`hookup-flow.yaml`, PRs #397 and #402):

`AcquireLease` → `Preflight` → `ApproveChangeSet` → `CreateChangeSet` →
`ChangeSetReady` → (`ReviewChangeSet` → `ApproveExecute` → `ExecuteChangeSet`
→ `WaitStack`) or `ChangeSetNoChanges` → `DescribeStack` → `StackReady` →
`ApproveReadBack` → `AttachSpokeMcpTargets` → `WriteRateLimits` → `ReadBack`
→ `Ingest` → `TestCall` → `Doctor` → `ReleaseLease` → `HookedUp`.

| State | What happens | Source |
| --- | --- | --- |
| `ChangeSetNoChanges` | A re-run with the same kit, parameters and tags gives a change set that CloudFormation marks `FAILED` with "The submitted information didn't contain changes". Lambda step `change_set_failed` treats only a reason that starts with `NO_CHANGES_REASON` as a no-op and the flow continues at `DescribeStack`; it skips `ApproveExecute` and `ExecuteChangeSet`, because there is nothing to execute. Any other reason, or no reason, raises `ChangeSetFailed`. | `hookup-flow.yaml`, `hookup_lambda.py` (`step_change_set_failed`) |
| `Ingest` | After `ReadBack`, step `ingest` runs one `StartIngestionJob` per attempt on the stage Knowledge Base, with an idempotency token. The job ID is kept in the receipt, so a retry reads the job and never starts another. It retries on `IngestionPending` every 20 s, at most 45 times (15 minutes). `IngestionFailed` (the job is not COMPLETE, scanned 0 documents, or failed any) goes to `CleanupOnFailure` and the lease release. | `hookup-flow.yaml` (`Ingest`), `hookup_lambda.py` |
| `Doctor` | The `knowledge-base` check needs the latest ingestion job COMPLETE with more than 0 documents scanned and 0 failed, and a `Retrieve` that returns at least 1 result. | `hookup_lambda.py` |

Who owns what: Build owns the documents and the flow owns ingestion.
onboarding-agent `tools/publish_docs.py` (onboarding-agent PR #30, run as
`aigp-np-live-check`) checks each document against `data/manifest.json`
(SHA-256, key `docs/<doc_id>.md`), puts it under the `docs/` prefix of the
Build source bucket, puts the manifest under `docs-manifests/<sha256>.json`
and records the pinned set (S3 version and SHA-256 of each object) in the
live-state register (`source_documents`). It puts nothing that is unchanged
and fails closed on a changed or unlisted document or a stale key under
`docs/`. The Knowledge Base data source reads only `InclusionPrefixes:
[docs/]`, so the signed hook-up kits under `hookup-kits/` in the same bucket
are no longer indexed (`use-case-dedicated-services.yaml`). The flow's task
role holds `bedrock:StartIngestionJob`, `GetIngestionJob` and
`ListIngestionJobs` on `knowledge-base/*`, the same scope as its `Retrieve`
grant (IAM catalog, `hookup-task`).

Each stage has its own live preflight (PR #402): `probe_kit.py
hookup-request` runs the preflight once per kit stage with that stage's
parameters, stack and `StageServiceRoleArns` role, and pins
`live-preflight-<seq>-<stage>.json`. The flow refuses a run whose pin names
another stage's stack or role.

### Failure codes

| Code | HTTP | When | Source |
| --- | --- | --- | --- |
| `BINDING_QUARANTINED` / `binding_not_verified` | 403 | The head has no entry for the client, or its `binding` is not `verified` | `shared_gateway.py` (`_admit`, `_guard`, `_custom_chain`), `docs/error-table.md` |
| `CONTROL_BUNDLE_INVALID` / `control_state_stale` | 503 | The Gateway head or the overrides are older than 120 s, or invalid | `shared_gateway.py` (`_admit`), `override_reader.py` |
| `PreflightFailed` (state `ReadBackFailed`) | none (flow) | A live fact differs from the plan, there is no quarantined binding to verify, or the CAS lost | `hookup_flow.py` (`read_back`), `hookup-flow.yaml` |
| `IngestionFailed` (state `Ingest`) | none (flow) | The ingestion job is not COMPLETE, scanned 0 documents or failed any; the flow cleans up and releases the lease | `hookup-flow.yaml` (`Ingest`) |
| `ChangeSetFailed` | none (flow) | The change set failed for a reason other than "no changes" | `hookup_lambda.py` (`step_change_set_failed`) |

## Timing

| Interval | Value | Source |
| --- | --- | --- |
| Interceptor poll | 45 s (`POLL_SECONDS`; AppConfig Data minimum 15 s) | `override_reader.py` |
| Staleness bound | `2 * 45 + 30` = 120 s | `override_reader.py` (`STALENESS_BOUND_SECONDS`) |
| Gateway head deploy | zero bake: `DeploymentDurationInMinutes` 0, `FinalBakeTimeInMinutes` 0, `GrowthFactor` 100 | `console.yaml` (`ControlBundlePointerStrategy`) |
| Read-back to admit (after PR #377) | execution SUCCEEDED → EventBridge → outbox deploy → next interceptor poll, so about one poll interval (up to 45 s) after the deploy | `console.yaml` (`HookupBindingRefreshRule`), `override_reader.py` |

## What broke on 2026-11-12 and the fix (after PR #377)

| Item | Detail |
| --- | --- |
| Symptom | np 2026-11-12 17:47: "Try the agent" got 403 `BINDING_QUARANTINED` / `binding_not_verified`. The Gateway head had the client `quarantined`. |
| Cause | On `main`, `advance_gateway_head` sets `binding=prior.binding if prior else "quarantined"`. Nothing reads the hook-up table, so nothing ever writes `verified`. The read-back had already verified `gateway-binding:use-case:probe:dev` (`client_ref` `use-case:probe`). |
| Fix | The read-back is the single owner of the binding state. The outbox derives `binding` from the VERIFIED binding documents and no longer copies `prior.binding`. `HookupBindingRefreshRule` makes a SUCCEEDED hook-up run refresh the bindings without a new Control head. |
| IAM and KMS | `ControlBundleOutboxRole` gets `dynamodb:Query` on the hook-up table with `dynamodb:LeadingKeys` = `worker-documents`, and `kms:Decrypt` on `HookupTableKeyArn` with `kms:ViaService` DynamoDB, both under condition `HasHookupFlow`. The KMS matrix row is in `apps/console/infra/kms-access-matrix/np-gateway-key.GatewayKey.yaml`. |
| Environment | The outbox gets `AIGP_HOOKUP_STATE_TABLE` = Console parameter `HookupApprovalTableName`. |
| Redeploy | Console stack only, then one refresh for np (PR #377 body). |

## Where preflight covers it

| Preflight and post-deploy hop | CI test |
| --- | --- |
| `control-delivery` hop `8-binding` (after PR #377): for each use case and stage, read `gateway-binding:{use_case}:{stage}` from the hook-up table. No record passes as "not hooked up". A `client_ref` that no approved client carries fails as `not_found`. A head entry whose `binding` differs from the record fails as `drift`, naming the table and the `gateway-head` profile. The hop needs hop `5-gateway-head` to have read a COMPLETE deployment. | `test_wiring_preflight.py::test_a_verified_binding_with_a_quarantined_gateway_head_entry_fails_naming_both_stores` (PR #377) |
| The outbox derives bindings only from read-back VERIFIED documents | `test_control_bundles.py::test_gateway_head_keeps_n_and_n_minus_1_and_binds_only_read_back_verified_clients`, `::test_a_verified_binding_names_its_client_by_client_id_or_allocation_use_case`, `::test_a_succeeded_hookup_run_refreshes_only_the_bindings_of_the_current_gateway_head` (PR #377) |
| The binding starts quarantined and only read-back verifies it | `test_hookup_flow.py::test_the_binding_is_created_quarantined_and_only_read_back_verifies_it`, `::test_a_live_fact_that_differs_after_apply_keeps_the_binding_quarantined` |
| The state machine runs read-back after apply and before the test call | `test_hookup_flow_asl.py::test_happy_path_runs_preflight_apply_read_back_and_test_call_in_order`, `::test_a_failed_stack_stops_before_read_back` |

The hop lives in `apps/console/infra/tools/wiring_preflight.py`. The
`control-delivery` stage is in report mode
(`apps/console/infra/iam-catalog/preflight-modes.yaml`), so the hop prints a
finding but does not block yet.

## Open points found while writing this page

- `step_read_back` creates the quarantined binding and verifies it in the same
  Lambda call. A binding that stays `quarantined` in the table therefore means a
  failed read-back, not a run that is still in progress.
- `binding_refs` reads at most 10 pages and then raises. That fails
  closed, but a very large hook-up table would stop every outbox run.
- Fixed: a read-back whose live facts differ from the plan moves an earlier
  `verified` document back to `quarantined` (CAS), and the refresh rule fires on
  every finished run. A run that fails before read-back (for example a failed
  stack that rolled back) keeps the earlier state on purpose.
