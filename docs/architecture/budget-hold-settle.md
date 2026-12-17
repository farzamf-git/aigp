# Budget hold → settle → reconcile

This page shows how one governed call through the shared Gateway holds money
before it runs, turns the hold into spend after it runs, and what charges a
hold that nobody settled. It also shows the AWS Budgets backstop. The facts
come from `main` on 2026-11-12. Each row names the file that holds the fact.

![Budget hold, settle and reconcile](budget-hold-settle.png)

Sources: [budget-hold-settle.drawio](budget-hold-settle.drawio) (editable),
[budget-hold-settle.svg](budget-hold-settle.svg), [budget-hold-settle.png](budget-hold-settle.png).

## The story

| Role | Real thing |
| --- | --- |
| Rule sheet | The spending limits that Control publishes in the hub bundle and that reach the Gateway head (`gateway_budget`, `budgets`) |
| Cashier | The Request interceptor Lambda |
| Logbook | The DynamoDB budget ledgers: one counter per level and window, plus one hold line per call |
| Kitchen | The Gateway target: a model route, an AgentCore Runtime or a tool |
| Accountant | The Response interceptor Lambda |
| Night auditor | The Reconcile Lambda, started every 5 minutes |
| Bank | AWS Budgets with a Budgets action that denies model calls, after a person approves |

1. The cashier reads the rule sheet. If there is no rule sheet, nobody is served.
2. The cashier writes a deposit in the logbook, on every level at once (account,
   line of business, use case, agent). If one level that refuses would go over
   its limit, there is no deposit and the caller gets "no" (403 `BUDGET_EXCEEDED`).
3. With the deposit written, the order goes to the kitchen.
4. The kitchen answers. The accountant changes the deposit into the real charge.
   If the kitchen failed before it started, the accountant gives the deposit
   back. If nobody knows whether the kitchen did the work, the accountant keeps
   the full deposit as spent.
5. If the accountant never comes (a crash, a lost answer), the slip expires
   after 15 minutes. Every 5 minutes the night auditor finds expired slips and
   charges them in full. The night auditor never gives money back.
6. The bank looks at the real AWS bill. It is slow (a few updates a day). When
   the month goes past a threshold, it asks the owner, and after a "yes" it
   stops every role that can call a model. It is a backstop, not the limit.

## The technical version

### Resources

| Resource | Name (np) | Holds | Source |
| --- | --- | --- | --- |
| Request interceptor | `aigp-np-gw-interceptors-request` (`RequestFunction`, reserved concurrency 8, timeout 30 s) | Admission, Guardrail input check, the holds | `apps/console/infra/templates/shared-interceptors.yaml`, `shared_gateway.py` (`request_handler`) |
| Response interceptor | `aigp-np-gw-interceptors-response` (`ResponseFunction`, reserved concurrency 8, timeout 60 s) | Settlement | `shared-interceptors.yaml`, `shared_gateway.py` (`response_handler`) |
| Reconcile function | `aigp-np-gw-interceptors-reconcile` (`ReconcileFunction`, reserved concurrency 1, timeout 300 s) | Expired holds | `shared-interceptors.yaml`, `shared_gateway.py` (`reconciliation_handler`) |
| Schedule | `ReconciliationSchedule`: `rate(5 minutes)`, input `{"operation":"reconcile-expired","limit":100}`, 2 retries | Starts the reconcile | `shared-interceptors.yaml`, `apps/console/infra/async-hops.yaml` |
| Alarm | `ReconcileErrorAlarm`: Lambda `Errors` > 0 in 300 s | A reconcile run with a failed settlement | `shared-interceptors.yaml` |
| Routing table | `aigp-np-gw-request-routing` (pk `request_id`) | Claim and replay guard: `pending` → `admitted` | `np.toml` `[gateway.foundation] RoutingTableName`, `shared_gateway.py` (`DynamoDBGatewayRouting`) |
| Client budget ledger | `BudgetLedger` of stack `aigp-np-gw-client-state` (pk, sk; GSI `runtime-timeout`) | Use case and agent counters, and every hold line | `apps/console/infra/templates/np-gw-client-state.yaml` |
| Client correlation table | `GatewayCorrelation` of `aigp-np-gw-client-state` (pk `request_id`; GSI `pending-expiry` on `status` + `expires_at_epoch`) | One row per call that lists its holds | `np-gw-client-state.yaml`, `sdk/.../finops/integrations/gateway/dynamodb.py` |
| Shared ledger | `aigp-np-gw-budget-ledger` (`SharedBudgetLedger` in `aigp-np-gw-foundation`) | Account and LoB counters, so those limits total across every client | `apps/console/infra/templates/shared-services.yaml`, `np.toml` `SharedLedgerTableName`, `sdk/.../finops/contracts/models.py` (`SHARED_BUDGET_SCOPES`) |
| Caps | AppConfig `gateway-head` profile: `gateway_budget` (single-request limit and per-level limits) and each client's `budgets` | What the ledger enforces | `control_bundle_outbox.py` (`advance_gateway_head`), `override_reader.py` |
| Backstop | Stack `aigp-np-budget-backstop`: `Budget` `aigp-np-demo`, `BudgetAction`, `InvokeDenyPolicy`, `BudgetsActionRole` | The lagging account limit | `apps/console/infra/templates/budget-action-backstop.yaml`, `np.toml` `[stack_steps.np-budget-backstop]` |

The interceptor roles get exact DynamoDB actions on these tables from
`apps/console/infra/tools/shared_gateway_permissions.py` (for example
`ReconcileRole` gets `dynamodb:Query` on `BudgetLedger/index/runtime-timeout`).

### Caps in np today

The hub file `apps/console/infra/config/np-hub-v6.json` (`np.toml` `hub_file`)
sets `gateway_budget.single_request_limit_usd` = 1.00, and day limits of 50 USD
at `use_case` and `agent` level. `aws_budgets_backstop` is 200 USD a month with
the action at 80 %. Every window is a calendar month for the five Control levels
(`budgets.py`, `WINDOW`); the `gateway_budget` limits carry their own window.

### States

| Store and field | State | Who writes | Who reads | Meaning |
| --- | --- | --- | --- | --- |
| Routing table `status` | `pending` | Request interceptor (`claim`, create-only) | Request and Response interceptors | The native request ID is taken; a second claim is 409 `REQUEST_REPLAY` |
| Routing table `status` | `admitted` | Request interceptor (`admitted`, CAS on `pending` and the configuration digest) | Response interceptor | The call was sent to the target |
| `GatewayCorrelation.status` | `reserved` | Request interceptor (`put_if_absent`, TTL 900 s in `expires_at_epoch`) | Response interceptor, Reconcile | Holds exist; nobody settles them yet |
| `GatewayCorrelation.status` | `settling` | Response interceptor or Reconcile (`claim_settlement` / `claim_reconciliation`, 30 s lease, `lease_token`) | The same two | One settler owns the row; an expired lease can be taken over |
| `GatewayCorrelation.status` | `settled` | `mark_settled` (with the observation outbox row in one transaction) | Observation sweeper | Final. `outcome` is `success`, `unknown`, `pre_dispatch` or `reconciled-conservative` |
| Ledger hold `status` | `reserved` | `DynamoDBBudgetLedger.reserve` (one `TransactWriteItems` for every level counter plus the hold, CAS on each counter `version`; GSI `gsi1pk` = `gateway-reservation#pending`) | Response interceptor, Reconcile | Money is counted in `reserved` on each counter |
| Ledger hold `status` | `committed` | `complete` (receipt amount) or `settle_conservative` (the full hold) | Budget reads, projections | Moved from `reserved` to `spent` |
| Ledger hold `status` | `released` | `release_many` (error before dispatch, or a denial ladder release) | - | Taken out of `reserved`; no spend |

State names: `ReservationStatus` in `sdk/runtime/src/agentic_harness/governance/finops/contracts/models.py`;
correlation states in `sdk/.../finops/integrations/gateway/dynamodb.py`; routing
states in `shared_gateway.py` (`DynamoDBGatewayRouting`).

### Steps

| Step | What happens | Source |
| --- | --- | --- |
| 1 | The Gateway calls the Request interceptor. `_admit` reads the Gateway head; `_budget_policy` builds the SDK `BudgetPolicy` from `gateway_budget` plus the five levels (`five_level_policy`). No caps on the head is 409 `CONTROL_BUNDLE_INVALID` `gateway_budget_undefined`. A route ceiling above the single-request limit is 403 `ADMISSION_DENIED` `single_request_limit_exceeded`. All of this is before any claim or hold. | `shared_gateway.py` (`request`, `_budget_policy`), `budgets.py` |
| 2a | The interceptor claims the native request ID in the routing table (`pending`). | `shared_gateway.py` (`DynamoDBGatewayRouting.claim`) |
| 2b | The SDK interceptor reserves one hold per monetary component. Each hold writes every level counter and the hold line in one `TransactWriteItems`, or none of them. Account and LoB counters go to the shared ledger, the others to the client ledger. A `deny` level that would pass its limit returns no hold: 403 `BUDGET_EXCEEDED` (`aggregate-budget-limit-exceeded`). A `throttle` or `warn` level keeps the hold. Write conflicts are retried 5 times, then 503 `SETTLEMENT_UNAVAILABLE` `budget_hold_contention`. Then it writes the correlation row (`reserved`). | `sdk/.../finops/integrations/gateway/interceptor.py` (`request`), `sdk/.../finops/reservations/service.py` (`BudgetGuard.reserve`), `sdk/.../finops/providers/aws/dynamodb.py` (`reserve`, `max_attempts=5`) |
| 3 | The route is marked `admitted` and the call goes to the target. | `shared_gateway.py` (`routing.admitted`) |
| 4 | The Gateway calls the Response interceptor with the answer. | `shared-interceptors.yaml` (`ResponseGatewayPermission`) |
| 5 | The Response interceptor claims the correlation row (30 s lease) and settles each hold: success commits the receipt amount (an HTTP route or a receipt-less tool result commits the approved maximum, `_amount`); a native error after dispatch commits the full hold (`unknown`); a native error before dispatch releases the holds (`pre_dispatch`). Then `mark_settled`. If it cannot prove settlement of a successful answer, it returns 503 `SETTLEMENT_UNAVAILABLE` `settlement_unavailable`. | `shared_gateway.py` (`response`, `_settle`, `_settle_native_error`, `_amount`), `interceptor.py` (`response`) |
| 6 | Every 5 minutes the schedule starts the Reconcile function. For each client it queries `pending-expiry` for `reserved` and `settling` rows past `expires_at_epoch` with no live lease, claims each, commits every hold in full and marks `reconciled-conservative`. With the remaining limit it settles orphan holds (a hold with no correlation row) from the ledger GSI `runtime-timeout` the same way. A run with any failure raises, which the alarm reports. | `shared_gateway.py` (`reconcile`, `reconciliation_handler`), `interceptor.py` (`reconcile_expired`), `dynamodb.py` (`expired_unsettled`, `expired_gateway_reservations`) |

### Failure codes

| Code | HTTP | When | Source |
| --- | --- | --- | --- |
| `BUDGET_EXCEEDED` | 403 | A `deny` level would pass its limit; the ledger refuses the hold. Passed through unchanged. | `sdk/.../gateway/events.py` (`deny`, default 403), `budgets.py` |
| `ADMISSION_DENIED` `single_request_limit_exceeded` | 403 | The route's maximum is above Control's single-request limit | `shared_gateway.py` (`_budget_policy`) |
| `CONTROL_BUNDLE_INVALID` `gateway_budget_undefined`, `budget_rules_invalid`, `session_budget_requires_temporal_policy` | 409 | No caps on the head; rules that name another scope; any `SESSION` rule (the Runtime → Gateway hop carries the session only inside the WAT, so a per-session limit is a native Dogwood temporal policy) | `shared_gateway.py` (`_budget_policy`) |
| `UNPRICED_TARGET` | 400 | A component has no price | `interceptor.py` (`request`) |
| `SETTLEMENT_UNAVAILABLE` `budget_hold_contention` | 503 | 5 hold write tries lost on version conflicts; retry is safe | `shared_gateway.py` (`request`), `dynamodb.py` |
| `SETTLEMENT_UNAVAILABLE` `settlement_unavailable` | 503 | Settlement of a successful answer cannot be proven | `shared_gateway.py` (`response`) |
| `ADMISSION_DENIED` `admission_unavailable` | 403 | Any other admission error; uncertain holds stay for the reconcile | `shared_gateway.py` (`request`) |

## Timing

- Caps change in the interceptors within the Gateway head poll: 45 s, stale at
  120 s (503 `control_state_stale`). See [control-delivery.md](control-delivery.md).
- A hold written for a call that never settles stays `reserved` until its
  correlation row expires (900 s, `correlation_ttl_seconds` default in
  `shared_gateway_configuration.py`; np sets no other value). The next reconcile
  run (every 5 min) charges it. So the worst case is about 20 minutes in which the
  money counts as reserved, then it counts as spent.
- A settler's lease is 30 s (`settlement_lease_seconds` default in
  `interceptor.py`). A crashed settler's row is free again after it.
- A reconcile run handles at most 100 rows per client; the rest wait for the next run.

## The backstop

`budget-action-backstop.yaml` creates a monthly `COST` budget and one
`APPLY_IAM_POLICY` Budgets action with `ApprovalModel: MANUAL`. At the threshold
the approver gets an email. Only after the approval does the action attach
`InvokeDenyPolicy` (deny `bedrock:InvokeModel*`, `bedrock-agentcore:InvokeAgentRuntime*`,
`bedrock-agentcore:InvokeGateway`) to the target roles. `BudgetsActionRole` can
attach and detach only that policy. The targets in np are the Gateway execution
role (it signs the inference targets' model calls), each kit stage's Runtime
and Knowledge Base roles, and the Console API role (`np.toml`
`TargetRoleNames`). Budgets data lags (up to three updates a day), so the
per-request hold stays the real limit.

## Where preflight covers it

| Check | What it proves | CI test |
| --- | --- | --- |
| Deploy preflight family `budget_backstop` (`deploy_preflight.py` `budget_backstop_failures`), report mode (`preflight-modes.yaml`) | Each target role exists with the `aigp-np-boundary` boundary; the action role may `iam:AttachRolePolicy` the deny; the deny makes `bedrock:InvokeModel` on every catalog profile an explicit deny | `apps/console/api/tests/test_budget_backstop.py` |
| Wiring preflight hop `6-interceptors` (`wiring_preflight.py`) | The Reconcile function names the same foundation IDs and approved configuration as the other interceptors | `test_wiring_ci.py::test_handler_environment_is_complete` |
| `np_acceptance.py` `check_budget` (live acceptance, not preflight) | A tiny hub budget makes "Try the agent" return 403 `BUDGET_EXCEEDED`; the hub is restored | - |
| Unit tests | Hold, settle, release and reconcile paths | `test_shared_gateway.py` (`test_lost_correlation_write_keeps_orphan_holds_and_sdk_reconciles`, `test_reconciliation_schedule_is_closed_and_failed_settlement_signals_failure`, `test_error_before_dispatch_releases_the_holds`, `test_hold_contention_is_retryable_and_never_admission_denied`, `test_no_control_caps_on_the_head_admit_nothing_and_hold_nothing`), `test_budgets.py`, `test_budget_single_owner.py` |

No preflight hop checks the hold path itself: that the schedule is `ENABLED`,
that the interceptor roles can write the three tables, or that the reconcile
finds no backlog.

## Open points found while writing this page

- The refusal for an exceeded budget is 403 `BUDGET_EXCEEDED`, not 409
  (`events.py` default; `np_acceptance.py` expects 403). The 409s on this path are
  `CONTROL_BUNDLE_INVALID`.
- No preflight hop covers the hold path (see above). A disabled
  `ReconciliationSchedule` or a missing DynamoDB grant would show only as stuck
  holds or 403 `admission_unavailable`.
- PR #269 (EXE-6 retry and settlement safety) is open and on hold. This page
  describes `main` without it.
