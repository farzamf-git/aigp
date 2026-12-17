# Hook-up stage lease

This page shows the lease that lets only one hook-up run work on a use case
and stage at a time. It shows how a run takes the lease, gives it back, keeps
it when the stack may still change, and how the next run takes it over. The
facts come from `main` on 2026-11-12. Each row names the file that holds the
fact.

![Hook-up stage lease](stage-lease.png)

Sources: [stage-lease.drawio](stage-lease.drawio) (editable),
[stage-lease.svg](stage-lease.svg), [stage-lease.png](stage-lease.png).

## The story

Each stage of a use case is a room with one key. Only the worker who holds
the key can work in the room.

| Role | Real thing |
| --- | --- |
| Room | One use case and stage, for example `use-case:probe` and `dev` |
| Worker | One hook-up run: a Step Functions execution `{use case}-{stage}-{attempt_seq}` |
| Key on the hook | The lease item `stage-lease:{use case}:{stage}` in the hook-up table |
| Logbook | The hook-up table (`HookupTable` in stack `aigp-np-hookup`) |
| Clock | `lease_until`, 8 hours after the key was taken |
| Caretaker | The lease step's check of the old run and its stack (`DescribeExecution`, `DescribeStacks`) |

1. A worker takes the key before doing anything else.
2. When the work ends, well or badly, the worker hangs the key back.
3. A second worker who comes while the key is taken is sent away.
4. If the last worker left without hanging the key back, the caretaker checks
   that the worker really left and that nothing in the room is still moving.
   Only then does the key pass to the new worker.
5. The next room (the next stage) opens only after a successful run in this
   room.

## The technical version

### Resources

| Resource | Name | Source |
| --- | --- | --- |
| State machine | `HookupFlow` (STANDARD), register `HookupStateMachineArn` = `aigp-np-hookup/HookupFlowArn` | `apps/console/infra/templates/hookup-flow.yaml`, `apps/console/infra/config/np.toml` |
| Task Lambda | `TaskFunction`, one handler; steps `lease` and `release` | `hookup-flow.yaml`, `apps/console/api/src/aigp_console_api/onboarding/hookup_lambda.py` (`STEPS`) |
| Table | `HookupTable` (pk/sk, KMS with `PlatformEncryptionKeyArn`), register `HookupApprovalTableName` = `aigp-np-hookup/HookupTableName`. The same table holds approvals, leases, bindings and receipts. | `hookup-flow.yaml`, `np.toml` |
| Lease item | pk `worker-documents`, sk `stage-lease:{use_case_ref}:{stage}` | `onboarding/leases.py` (`lease_ref`), `hookup_lambda.py` (`deps_from_environment`, `kind="worker-documents"`) |
| Task role statements | `ApprovalsLeasesBindings` (GetItem, PutItem, DeleteItem on the table), `OrphanedLeaseHolder` (`states:DescribeExecution` on `HookupFlow-*`), `OrphanedLeaseStack` (`cloudformation:DescribeStacks` on `aigp-hookup-*`) | `hookup-flow.yaml` (`TaskRole`) |

### Lease fields

| Field | Meaning | Source |
| --- | --- | --- |
| `use_case_ref`, `stage` | The room | `leases.py` (`StageLease`) |
| `kit_digest` | The signed kit this run deploys | `leases.py` |
| `release_seq` | The release the kit belongs to; an older one is refused | `leases.py` |
| `attempt_seq` | The attempt; part of the execution name | `leases.py`, `hookup_flow.py` (`execution_name`) |
| `owner_token` | `{kit_digest}:{stage}:{attempt_seq}`, computed, not stored | `leases.py` |
| `lease_until` | Take time + 8 h (`lease_ttl`) | `hookup_lambda.py` (`deps_from_environment`) |
| `version` | CAS revision for a take-over | `leases.py`, `contracts.py` (`WorkerDocument.version`) |

### States

The lease has no status field. The state is the item, its `lease_until` and
the end state of the run that holds it.

| State | Who writes | Who reads | Meaning |
| --- | --- | --- | --- |
| No lease | `step_release` deletes the item | `step_lease` | The stage is free |
| Held | `step_lease` (`acquire`, `put_if_absent`) | `step_lease` of other attempts | One attempt works on the stage until `lease_until` |
| Held after failure | Nobody: the run ends in `FailedLeaseHeld` and leaves the item | Next `step_lease` | The run failed while the stack may still change, or the release failed |
| Held, expired | Nobody: the clock passes `lease_until` | Next `step_lease` | 8 h passed and the holder is not yet settled |
| Taken over | `step_lease` (`put_if_version`, `version + 1`) | Later `step_lease` | A new attempt holds the lease after the holder settled |
| Released | `step_release` (`release`, owner check then `DeleteItem`) | - | The run ended in `HookedUp` or `Failed` |

### Steps

| Step | What happens | Source |
| --- | --- | --- |
| 1 | The approver calls `POST /v1/execute/hookups/{hookup_ref}/approve`. The Console checks promotion, records the approval and calls `StartExecution` with the name `{use case}-{stage}-{attempt_seq}`. A lost response is retried with the same name. | `apps/console/api/src/aigp_console_api/hookup_routes.py` (`approve`) |
| 2 | The first state after `Init` is `AcquireLease`. It calls the `lease` step with `use_case_ref`, `stage`, `kit_digest`, `release_seq`, `attempt_seq` and its own `execution_arn`. | `hookup-flow.yaml` (`AcquireLease`) |
| 3 | `acquire` writes the item with `attribute_not_exists(pk)`. If the item exists: the same `owner_token` and `release_seq` returns the held lease (duplicate dispatch, C1); an older `release_seq` is refused; a settled holder is replaced with a CAS on `version`; a live lease is refused. | `leases.py` (`acquire`), `providers/aws/state.py` (`put_if_absent`, `put_if_version`) |
| 4 | Holder settled means: the holder's execution is `FAILED`, `TIMED_OUT` or `ABORTED`, and its stack `aigp-hookup-...` does not exist, is `REVIEW_IN_PROGRESS`, or is not `*_IN_PROGRESS`. Any other read error passes through. | `hookup_lambda.py` (`_holder_settled`, `TERMINAL_EXECUTION`) |
| 5 | Success path: `Doctor` goes to `ReleaseLease`, then `HookedUp` (Succeed). | `hookup-flow.yaml` (`ReleaseLease`) |
| 6 | Failure path: every failure after `AcquireLease` records `$.failure`, runs `CleanupOnFailure` and `Diagnose`, then `ReleaseLeaseOnFailure`, then `Failed`. | `hookup-flow.yaml` (notes on the states) |
| 7 | Held path: a stack that may still change ends in `FailedLeaseHeld`. That is a failed release step, a describe error in `SettleStack`, more than 1700 settle polls, or `StackPollBudgetExceeded`. | `hookup-flow.yaml` (`DescribeSettlingStack`, `SettleBudget`, `StackPollBudgetExceeded`, `ReleaseLease*` Catch) |
| 8 | `release` deletes the item only if its `owner_token` matches the run's token. Another attempt's lease is left alone. | `hookup_lambda.py` (`step_release`), `leases.py` (`release`) |

### Failure codes

| Code | HTTP | When | Source |
| --- | --- | --- | --- |
| `LeaseRefused` "held by attempt N" | none; the execution fails (Fail state `LeaseRefused`) | Another attempt holds the lease and `lease_until` is not reached | `leases.py`, `hookup-flow.yaml` (`LeaseRefused`) |
| `LeaseRefused` "release_seq X is older" | none; Fail state | The run's release is older than the lease's | `leases.py` |
| `LeaseRefused` "the previous lease expired; the reconciler must read the provider state first" | none; Fail state | The lease expired and the holder is not settled | `leases.py` |
| `LeaseRefused` "the lease changed while it was being replaced" or "vanished" | none; Fail state | A race on the take-over CAS | `leases.py` (`_replace`, `acquire`) |
| `FailedLeaseHeld` (error from `$.failure`) | none; Fail state | The run ended but kept the lease (step 7) | `hookup-flow.yaml` |
| `PromotionRefused` | 409 | Prepare or approve of a later stage without a succeeded run of the stage before, with another digest, or after the stage before re-ran | `onboarding/promotion.py`, `hookup_routes.py` (`bind`) |
| Draining | 409 | The use case is draining (EXE-9) | `hookup_routes.py` (`approve`) |

The Console shows a refused run through `GET /v1/execute/hookups/{hookup_ref}`
as status `FAILED` from `DescribeExecution`. It does not read the lease.

## Timing

| What | Value | Source |
| --- | --- | --- |
| Lease length (`lease_ttl`) | 8 h, "the longest stage window" | `hookup_lambda.py` (`deps_from_environment`) |
| Renew | None. `lease_until` is set once at acquire. | `leases.py` |
| Whole run | 7 days at most (`TimeoutSeconds` 604800) | `hookup-flow.yaml` |
| Wait for re-approval | Up to 6 days per wait (`TimeoutSeconds` 518400) | `hookup-flow.yaml` |
| Settle poll | 15 s, at most 1700 polls | `hookup-flow.yaml` (`SettleStack`, `SettleBudget`) |
| Take-over of a settled holder | At once, at the next `AcquireLease` | `leases.py` (`acquire`) |

## Effect on promotion

- The lease is per stage. A `dev` run and a `test` run can hold their
  leases at the same time
  (`test_hookup_flow.py::test_two_hookups_of_different_stages_at_the_same_time_both_hold_their_lease`).
- A second run of the same stage is refused while the lease is held. This is
  how a second promotion to a stage is stopped
  (`test_hookup_flow_asl.py::test_a_second_promotion_is_refused_by_the_lease`).
- The Console does not read the lease before `StartExecution`. The refusal
  comes from the run itself, so the approval is recorded and the execution
  then fails with `LeaseRefused`.
- Promotion to the next stage needs a `SUCCEEDED` run of the stage before
  with a facts receipt (`promotion.py`, `stage_evidence`). A run that ends in
  `Failed` or `FailedLeaseHeld` is not evidence, so the next stage stays
  closed until a run of this stage succeeds.
- A held lease after failure stops the same stage only. The next attempt
  takes it over once the old run is terminal and its stack is not changing.

## Where preflight covers it

No `wiring_preflight.py` hop and no `host.py` preflight reads the lease. The
CI tests cover it with no AWS call.

| What is checked | CI test |
| --- | --- |
| Duplicate dispatch, second attempt refused | `apps/console/api/tests/test_hookup_flow.py::test_duplicate_dispatch_is_a_no_op_and_a_second_promotion_is_refused` |
| Older `release_seq` refused | `test_hookup_flow.py::test_a_stale_release_seq_is_refused` |
| Expired lease freed only after a provider read | `test_hookup_flow.py::test_an_expired_lease_is_taken_over_only_after_the_reconciler_reads_the_provider_state` |
| Only the owner releases | `test_hookup_flow.py::test_release_only_removes_the_owners_lease` |
| Take-over of an orphaned lease | `test_hookup_flow.py::test_an_orphaned_lease_is_taken_over_at_once_only_when_its_holder_settled`, `::test_the_lease_step_takes_over_a_lease_left_by_a_terminal_run_with_a_settled_stack` |
| Every failure releases or ends held | `apps/console/api/tests/test_hookup_flow_asl.py::test_every_failure_after_the_lease_releases_it_or_ends_held_only_while_the_stack_may_change` |

## Open points found while writing this page

- No renew exists. A run can last 7 days (re-approval waits up to 6 days),
  but `lease_until` is 8 h. After 8 h a second attempt gets "the reconciler
  must read the provider state first". It is refused correctly while the
  holder runs.
- `leases.reconcile` is not called for hook-up stages. Only the reference
  provider's environment lease calls it (`providers/aws/reference.py`,
  `environment_lease`). For hook-up leases the take-over in `acquire`
  (`holder_settled`) does that work. The `leases.py` docstring and the
  `LeaseRefused` message still name a reconciler.
- `release` reads the item, checks the owner, then calls `DeleteItem` with
  no condition (`providers/aws/state.py`). Today only the holder releases,
  and a take-over needs the holder to be terminal, so the gap is small.
- No operator path clears a `FailedLeaseHeld` lease other than a new attempt
  of the same stage.
