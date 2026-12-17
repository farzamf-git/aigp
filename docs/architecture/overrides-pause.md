# Executor Pause → Gateway overrides

This page shows how an Executor's Pause, Disable route or Revoke credential
reaches every governed Gateway call, and how it is lifted. The facts come from
`main` on 2026-11-13. Each row names the file that holds the fact.

![Executor Pause and Gateway overrides](overrides-pause.png)

Sources: [overrides-pause.drawio](overrides-pause.drawio) (editable),
[overrides-pause.svg](overrides-pause.svg), [overrides-pause.png](overrides-pause.png).

## The story

| Role | Real thing |
| --- | --- |
| Supervisor | The Executor, a Console user with `execute:resilience` in the exact routing scope |
| Logbook | The Console's override records, one per target, each with a version number |
| Clerk | The overrides publisher inside the Console API |
| Noticeboard | The `GatewayOverrides` document in AWS AppConfig |
| Guards | The Gateway interceptors (request, response, reconcile) |

1. The supervisor writes a stop notice with an end time. It says "stop this use case" (Pause, Revoke credential) or "stop this one tool" (Disable route).
2. The notice goes into the logbook first. A line changes only if the writer saw its current number. The same request sent twice writes once.
3. The clerk copies every notice that has not ended onto the noticeboard. The clerk always copies the whole set, so a retry gives the same board.
4. The guards read the board again every 45 s. A caller that a live notice covers is turned away.
5. At its end time a notice stops counting, even if nobody takes it down.
6. To lift a notice early, the supervisor writes a new "restore" line. The clerk copies the board again.
7. If the guards cannot read a fresh board for 120 s, they turn every caller away. They do not guess.

## The technical version

### Resources

| Resource | Name in np | Owner | Source |
| --- | --- | --- | --- |
| Console API function | `ConsoleApiFunction` (routes `GET`/`POST /v1/execute/pause`, `POST /v1/execute/restore`) | Console stack | `apps/console/infra/templates/console.yaml`, `apps/console/api/src/aigp_console_api/executor_routes.py` |
| Override records | `overrides` collection in `ConsoleStateTable`, written with `idempotency` and `worker_documents` in one `commit_records` | Console stack | `console.yaml` (`ConsoleStateTable`), `apps/console/api/src/aigp_console_api/services.py` (`put_override`) |
| AppConfig application | `aigp-np-gw-control` (`${GatewayName}-control`, `GatewayName = "aigp-np-gw"`) | `aigp-np-gw-foundation` | `apps/console/infra/templates/shared-services.yaml` (`GatewayControlApplication`), `apps/console/infra/config/np.toml` |
| Overrides environment and profile | `gateway-overrides` (hosted, `AWS.Freeform`); its own environment, so a kill switch never waits behind a head deployment | `aigp-np-gw-foundation` | `shared-services.yaml` (`GatewayOverridesEnvironment`, `GatewayOverridesProfile`) |
| First document | `{"schema_version":"aigp.gateway-overrides.v1","overrides":[]}`, deployed when the stack is created | `aigp-np-gw-foundation` | `shared-services.yaml` (`GatewayOverridesInitial`, `GatewayOverridesInitialDeployment`) |
| Deployment strategy for Pause | `ControlBundlePointerStrategy` (`<console stack>-control-bundle-zero-bake`: 0 min, 0 bake, 100 %, LINEAR) | Console stack | `console.yaml` (`AIGP_GATEWAY_OVERRIDES_STRATEGY`, `ControlBundlePointerStrategy`) |
| Interceptors | `aigp-np-gw-interceptors-request`, `-response`, `-reconcile` | `aigp-np-gw-interceptors` | `apps/console/infra/templates/shared-interceptors.yaml` (`AIGP_GATEWAY_OVERRIDES_ENVIRONMENT`, `AIGP_GATEWAY_OVERRIDES_PROFILE`) |

The register supplies the IDs. `np.toml` `[platform_from_outputs]` maps
`GatewayAppConfigApplicationId`, `GatewayOverridesEnvironmentId` and
`GatewayOverridesProfileId` to the `aigp-np-gw-foundation` outputs for the
Console stack. The interceptors get the same outputs as `OverridesEnvironmentId`
and `OverridesProfileId`. The Console API writes the document only with the
`DeployGatewayOverrides` statement (`appconfig:CreateHostedConfigurationVersion`,
`appconfig:StartDeployment` on the application, profile, environment and
strategy ARNs, `console.yaml`, condition `HasGatewayOverrides`).

### The override record

`TargetAvailabilityOverride` (`sdk/runtime/src/agentic_harness/control_plane/routing/resilience/fleet.py`).

| Field | Meaning |
| --- | --- |
| `override_ref` | `override:` + SHA-256 of target and scope. One record per target and scope. |
| `target_ref` | `*` for Pause and Revoke credential (the whole client); the tool name for Disable route |
| `routing_scope` | The use case's routing scope, for example `application-environment:probe-np` |
| `action` | `disable` for the three Executor actions; `restore` lifts. `drain` also blocks; `probe` does not. `cap_budget` blocks no target: it caps the use-case budget. |
| `reason_code` | `executor_pause`, `route_disabled`, `credential_revoked`, `budget_capped` or `executor_restore`. A `TARGET_DISABLED` refusal carries it. |
| `budget_limit_usd` | `cap_budget` only (`target_ref` = `budget:use_case`, its own record): the use-case limit while the cap is live. The request interceptor folds it into the client's use-case rule as a refuse rule at the lower of the two limits, so a cap only tightens; the ledger then refuses the hold with 403 `BUDGET_EXCEEDED`. The np `budget` check uses it instead of republishing the hub. Documents that carry one are `aigp.gateway-overrides.v2`; the reader accepts v1 (no cap) and v2. |
| `expires_at` | Required and in the future. Restore keeps the current value. The store has no physical TTL. |
| `version` | 1 on create, then +1 on each write. The writer sends `expected_version`. |
| `requested_by_ref`, `authorization_decision_ref`, `created_at` | Who asked, the authorization decision, and when |

### States

| State | Blocking | How it is entered | Source |
| --- | --- | --- | --- |
| No record | No | — | `services.py` |
| `action = disable` | Yes, while `created_at <= now < expires_at` | `POST /v1/execute/pause` with `kind` `pause`, `disable_route` or `revoke_credential` | `executor_routes.py` (`pause`, `REASONS`), `fleet.py` (`blocking_overrides`) |
| `action = cap_budget` | No (the use-case budget is capped while `created_at <= now < expires_at`) | `POST /v1/execute/pause` with `kind` `cap_budget` and `budget_limit_usd` | `executor_routes.py` (`pause`), `fleet.py` (`budget_caps`), `shared_gateway.py` (`capped`) |
| `action = restore` | No | `POST /v1/execute/restore` while the target is blocking or capped. If it is not blocking, nothing is written, but the document is published again. | `executor_routes.py` (`restore`) |
| Expired | No | `expires_at` passes. The interceptor compares with its own clock, so no redeploy is needed. | `fleet.py` (`blocking_overrides`) |

### Steps

| Step | What happens | Source |
| --- | --- | --- |
| 1 | The Executor sends `POST /v1/execute/pause` with `routing_scope`, `kind`, `tool_name` (Disable route only), `expires_at`, `expected_version` and an `Idempotency-Key` header. The route checks `execute:resilience` in the exact routing scope. Super users (reads only), Builders and Executors of another spoke get 403. | `executor_routes.py` (`PauseRequest`, `put`) |
| 1a | The routing scope must exist and be granted (PR #404). The approved client's scope record (for np `application-environment:probe-np`) is written to the Console state table from the approved-configuration data file, which owns it, by `probe_kit.write_scopes` (in `hub-publish` and the create-only `probe_kit.py scopes`); a scope whose security domain is not the Console's is refused. `np.toml` `GroupScopeMappingsJson` grants that scope to `console-operator`. Before this, the Executor's pause got 403 `scope_denied` (np, 2026-11-13). Control-delivery hop `10-scopes` checks the record and that every group whose role has `execute:resilience` is granted the scope. | `probe_kit.py` (`write_scopes`), `apps/console/infra/config/np.toml`, `wiring_preflight.py` (`10-scopes`) |
| 2 | `put_override` checks the idempotency key and the version (CAS), then commits the override, a `worker_documents` result and the `idempotency` record in one `commit_records`. | `services.py` (`put_override`) |
| 3 | `publish` builds `GatewayOverrides` from every unexpired record of every scope. A hosted Console with no publisher refuses with 503 before anything is paused. Local development records it and returns `gateway_published: false`. | `executor_routes.py` (`publish`, `unexpired`) |
| 4 | `AppConfigOverridesPublisher` waits (5 polls, 1 s) while a deployment to the overrides environment is in progress, reads the newest hosted version, then re-reads the records and calls `CreateHostedConfigurationVersion` with `LatestVersionNumber` set to it. A `ConflictException` (another writer hosted first) re-reads, at most 3 times. It then deploys the newest hosted version with `StartDeployment` and the zero-bake strategy, unless one at least as new is already started. A bound that runs out answers 409 (retry with the same key). Each AWS call makes one attempt (2 s connect, 5 s read). All writers go through `executor_routes.OverridesWriter` (DR20). A failure answers 502; the same key replays and publishes the same set. A partial set of the four `AIGP_GATEWAY_OVERRIDES_*`/application variables fails closed at start. | `providers/aws/override_publisher.py`, `providers/aws/control_bundle_outbox.py` (`_deploy`) |
| 5 | Each interceptor execution environment holds an `AppConfigDocumentReader` for the overrides profile. It calls `GetLatestConfiguration` at most every 45 s and validates the document as `GatewayOverrides`. | `providers/aws/override_reader.py` (`configured_readers`, `AppConfigDocumentReader`) |
| 6 | Each call runs `_admit`. It refuses in this order: stale or invalid document (503), binding not verified (403 `BINDING_QUARANTINED`), live blocking override for `*` or the called tool in the client's `scope_ref` (403 `TARGET_DISABLED`), then the client version check. These refusals come before any routing claim or budget hold. | `providers/aws/shared_gateway.py` (`_admit`) |

### Failure codes

| Code | HTTP | When | Source |
| --- | --- | --- | --- |
| `TARGET_DISABLED` (detail = `reason_code`) | 403 | A live `disable` or `drain` override covers `*` or the tool | `shared_gateway.py` (`_admit`), `docs/error-table.md` |
| `CONTROL_BUNDLE_INVALID` / `control_state_stale` | 503 | No successful poll within 120 s, or the deployed document failed validation | `shared_gateway.py`, `override_reader.py` (`OverridesStale`) |
| Gateway path not configured | 503 | Hosted Console with no overrides publisher; nothing is paused | `executor_routes.py` (`publish`) |
| Recorded, not deployed | 502 | `CreateHostedConfigurationVersion` or `StartDeployment` failed; retry with the same key | `executor_routes.py` (`publish`) |
| Version conflict | 409 | `expected_version` is not the record's version, or names a record that does not exist | `services.py` (`put_override`) |
| Key reused | 409 | The `Idempotency-Key` belongs to another request | `services.py` (`put_override`) |
| Key missing | 400 | No `Idempotency-Key` header | `executor_routes.py` (`put`) |
| Bad request | 422 | `expires_at` not in the future; a tool name on Pause or Revoke; no tool on Disable route; tool name `*` | `executor_routes.py` (`PauseRequest`, `pause`) |

## Timing

| Stage | Time | Source |
| --- | --- | --- |
| Record and deployment | Inside the Pause request. The strategy has 0 min deployment and 0 min bake at 100 %. | `console.yaml` (`ControlBundlePointerStrategy`) |
| Interceptor pick-up | At most 45 s after the deployment for a warm execution environment (`POLL_SECONDS`). A new environment polls on its first call. AppConfig Data refuses a poll interval below 15 s (`MIN_POLL_SECONDS`). | `override_reader.py` |
| Fail closed | No successful poll for `2 * 45 + 30` = 120 s gives 503 `control_state_stale` on every call (`STALENESS_BOUND_SECONDS`) | `override_reader.py` |
| Expiry | Exact, on the interceptor's clock. No deployment. | `fleet.py` (`blocking_overrides`) |
| Restore | Same path and timing as Pause: up to 45 s until calls pass again | `executor_routes.py` (`restore`) |
| Live check | np acceptance pauses for 15 min (`pause_minutes`), polls every 15 s until `TARGET_DISABLED` appears, then restores and checks `blocking_target_refs` is empty | `apps/console/infra/tools/np_acceptance.py` (`check_target_disabled`), `np.toml` |

## Pause on the policy engine (11 Dec changes)

A pause also writes a Cedar forbid to the shared policy engine
(`policy_routes.PauseForbids`); it blocks only once that forbid is `ACTIVE`.
These rows describe that path on `main` after PRs #811 to #818.

| Fact | Source |
| --- | --- |
| A pause, restore or other policy-only change updates the engine and the scope's policy set, and its receipt names the head it applied on and the set's digest. The hub `bundle_ref` stays, so spokes keep resolving. Only a real hub publish bumps the version (#811). | `policy_routes.py`, `governed-call.md` |
| Policy writes retry AgentCore Policy throttling only: at most 3 attempts, 1 s and 2 s backoff, inside a 6 s budget. Every other error and the last throttle return unchanged (429 with the AWS code and request ID) (#812). | `policy_routes.py` (`AgentCorePolicyEngine.apply`) |
| Converging a scope reads the engine with `ListPolicies` pages (100 per page) and calls `GetPolicy` only while it waits on policies it created or updated. Before, one `GetPolicy` per policy hit the 5 TPS account quota (#813). | `policies/backends/agentcore/control_plane.py` |
| Every policy writer (publish, activate, remove, set mode, emergency, pause and restore) builds its desired set only after the pending write commits, and answers 409 while it still runs. This stops a restore and a later write from re-arming a `*` forbid (np r5-c, 11 Dec) (#815). | `policy_routes.py` (`_settled`) |
| `GET /v1/execute/pause` reads the engine itself, one `ListPolicies` listing reused for 1 s per container. A forbid the engine may still enforce while its record says restore, expired or nothing is in `blocking_target_refs` and in `engine_active_without_override`; `engine_state` gives each such target's `status` and `mode`. An engine read error fails the view. A restore of such a target lifts the forbid again with no new record (#816, #818). | `executor_routes.py` (`view`, `restore`), `pause_state.schema.json` |
| np acceptance verifies a restore only when the view shows nothing blocking, pending or engine-active. It waits while the engine lists the target `UPDATING`, bounded by `deadlines_seconds.policy_settle` (900 s), and fails early on `ACTIVE` with mode `ACTIVE` (#818). | `np_acceptance.py` (`restore_read_back`), `np.toml` |

## Where preflight covers it

The `control-delivery` stage in `apps/console/infra/tools/wiring_preflight.py`
runs hop `7-overrides`. It checks that `ConsoleApiFunction` names the same
application, environment and profile as the `aigp-np-gw-foundation` outputs,
that it names a strategy that exists, that the profile validators are draft-04,
and it simulates the Console API role on the application, profile, environment
and strategy ARNs. Hop `6-interceptors` checks that the interceptors name the
same foundation IDs and that poll plus deployment time stays within 120 s.
Hop `10-scopes` (PR #404) checks that the paused scope has its Console scope
record and that every group whose role has `execute:resilience` is granted it.
The live acceptance check `target-disabled` (`np_acceptance.py`, PR #403)
pauses, expects `TARGET_DISABLED`, restores, then polls with
`override_reader.POLL_SECONDS` until a call is no longer refused, within
`STALENESS_BOUND_SECONDS`. It records `restore_verified`; a restore not seen in
time is UNKNOWN.

| Check | CI test |
| --- | --- |
| Hop `7-overrides`, missing application ARN on the publisher role (#345) | `apps/console/api/tests/test_wiring_preflight.py::test_345_an_application_arn_the_publisher_role_lacks_fails_overrides` |
| Pause blocks the use case and publishes the document | `apps/console/api/tests/test_executor_routes.py::test_pause_blocks_the_whole_use_case_and_publishes_the_gateway_document` |
| Disable route and Revoke credential use the same path | `test_executor_routes.py::test_disable_route_and_revoke_credential_use_the_same_override_path` |
| Restore is idempotent; a moved record is a conflict | `test_executor_routes.py::test_restore_is_idempotent_and_a_moved_record_is_a_conflict` |
| A failed deploy retries with the same key; no publisher refuses; all-or-nothing settings | `test_executor_routes.py::test_a_failed_gateway_deploy_is_retryable_with_the_same_key`, `::test_hosted_console_without_a_publisher_refuses`, `::test_publisher_configuration_is_all_or_nothing` |
| The interceptor refuses before any ledger write | `apps/console/api/tests/test_shared_gateway.py::test_paused_application_denied_target_disabled_before_any_ledger_write` |
| One overrides profile for the API and the interceptors | `apps/console/api/tests/test_wiring_ci.py::test_the_outbox_and_the_interceptors_read_one_gateway_head` |

## Open points found while writing this page

- `GatewayOverridesProfile` has no validator (`shared-services.yaml`). Hop `7-overrides` checks validators are draft-04, so with none it has nothing to check. A malformed document is caught only by the interceptor reader, which then refuses every call with 503.
- Pause deploys with the Console stack's `ControlBundlePointerStrategy`. The foundation's own `GatewayControlStrategy` is used only for the first empty document. Both are zero-bake today, so there is no gap, but there are two owners of one setting.
- Restore publishes the document again even when nothing was written. This is harmless (same set), but each such call creates a new hosted configuration version.
