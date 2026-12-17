# Client versions: N and N-1

This page shows how a hub head gives each Gateway client a version N, how the
Gateway head keeps the previous version N-1, and how the interceptors check
both. The facts come from `main` on 2026-11-13 (after DR24, PR #405). Each row names the file that
holds the fact.

![Client versions N and N-1](client-versions.png)

Sources: [client-versions.drawio](client-versions.drawio) (editable),
[client-versions.svg](client-versions.svg), [client-versions.png](client-versions.png).

## The story

| Role | Real thing |
| --- | --- |
| Rule sheet | The hub head: the newest signed Control bundle and its catalog |
| Clerk | The outbox Lambda function |
| Noticeboard | The Gateway head document in AppConfig |
| Badge number | The client version: one digest per client |
| Guards | The Request, Response and Reconcile interceptors |
| Visitor | A Gateway client (an agent or an app with a `client_id`) |

1. A new rule sheet arrives.
2. The clerk works out a badge number for each visitor. The number mixes the
   visitor's own approved settings with the rule sheet. So new rules give every
   visitor a new number.
3. The clerk pins the new number on the noticeboard first. The clerk keeps the
   previous number next to it, and removes anything older.
4. The guards read the noticeboard every 45 seconds. The guards work out the
   number themselves, the same way, and check that it is on the board.
5. A visitor whose number is on the board gets in. A call that started under
   the previous number can still finish, but the guards keep the full deposit.
6. Any other number is turned away. A second rule change retires the oldest
   number.

## The technical version

### Resources

| Resource | Name in np | Owner | Source |
| --- | --- | --- | --- |
| Head item | Console state table, pk `control-bundle-head`, sk the hub scope | Control (Console publish) | `apps/console/api/src/aigp_console_api/control_bundles.py` |
| Outbox | `ControlBundleOutboxFunction`, event source `HeadStream` | Console stack | `apps/console/infra/templates/console.yaml` |
| Gateway head | AppConfig application `aigp-np-gw-control` (`${GatewayName}-control`), environment and profile `gateway-head` (hosted, `AWS.Freeform`) | Register: `aigp-np-gw-foundation` outputs `GatewayControlApplicationId`, `GatewayHeadEnvironmentId`, `GatewayHeadProfileId` | `apps/console/infra/templates/shared-services.yaml`, `apps/console/infra/config/np.toml` |
| Deployment strategy | `ControlBundlePointerStrategy` (zero-bake). The outbox uses it for the pointer and the Gateway head. | Console stack | `console.yaml`, `control_bundle_outbox.py` (`publish`) |
| Approved configuration | One S3 object in `ConsoleManifestBucket`. Its pin (key, version, SHA-256) is one hosted version of the `approved-configuration` profile in the same AppConfig application (DR24 A1); the interceptors and the outbox read it at run time (`AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION`, `_ENVIRONMENT`, `_PROFILE`). | `host.py approved-configuration` (the only writer); register `artifacts.approved-configuration` | `shared-services.yaml`, `platform_onboarding.py` (`configured_reference`), `host.py` (`deploy_pin`) |
| Interceptors | Request, Response and Reconcile Lambda functions | Execution | `apps/console/infra/templates/shared-interceptors.yaml`, `apps/console/api/src/aigp_console_api/providers/aws/shared_gateway.py` |

### How N is computed

`client_version(configuration, client, enforced)` in `shared_gateway.py`:

```
N = content_digest({
  "client":   client_configuration_digest(configuration, client),   # gateway config without "clients" + this client
  "enforced": {"bundle_digest": ..., "catalog_digest": ...}        # from the hub head (enforced_bundle)
})
```

- The outbox and the interceptor both call `client_versions`
  (`shared_gateway.py`; the outbox through `approved_client_versions`). So they
  get the same N when they read the same approved configuration and the same
  `enforced`. `host.py control-delivery` hop `9-versions` checks the deployed
  head against the N computed from the interceptors' approved configuration.
- Both sides read the approved configuration through the same pin, served at
  run time by the `approved-configuration` AppConfig profile. A new pin
  (`host.py approved-configuration`) starts one outbox rebuild
  (`rebuild_gateway_head`, event source `aigp.approved-configuration`). The
  outbox raises until its own reader has polled the new pin, so the rebuilt
  head uses the same configuration as the interceptors. A Console stack update
  still triggers a rebuild through `GatewayHeadRebuildRule` (for a code change).
- `client_configuration_digest` leaves out the other clients. Onboarding
  another client does not change this client's N.
- A new bundle digest or a new catalog digest changes every client's N.
- A spoke head keeps the enforced hub bundle of the current Gateway head
  (`publish`). So a spoke head does not change N.

### Versions per client

`ClientControl.versions` in `override_reader.py` has one or two distinct
digests: N first, then N-1.

| State | When | Source |
| --- | --- | --- |
| `(N)` | A client's first hub head. The client also starts `quarantined` (see [binding-lifecycle](binding-lifecycle.md)). | `control_bundle_outbox.py` (`advance_gateway_head`) |
| `(N, N-1)` | The next head gives the client a different N. The outbox keeps only the first entry of the previous list. | `advance_gateway_head` (`kept`) |
| `(N+1, N)` | One more change. The old N-1 is retired. | `advance_gateway_head` |
| `(N, N-1)` again | A head or a rebuild gives the same N (a re-run, a spoke head, a Guardrail-only change, a hook-up or stack-update rebuild). The list stays as it is, so a rebuild is idempotent. | `advance_gateway_head`, `test_control_bundles.py::test_gateway_head_keeps_n_and_n_minus_1_and_binds_only_read_back_verified_clients` |
| Missing | The client is no longer in the approved configuration. The outbox drops it. | same test |

### Steps

The numbers match the numbered circles in the diagram.

| Step | What happens | Source |
| --- | --- | --- |
| 1 | The head item commit starts the outbox through the table stream (`NEW_IMAGE`, `BatchSize` 10 coalesced into one head version, `MaximumRetryAttempts` 10, then `ConsoleDeadLetterQueue`). | `console.yaml` (`HeadStream`) |
| 2 | The outbox reads the Gateway head the environment serves (the newest COMPLETE deployment, `ListDeployments`; a deployment in progress raises so the trigger retries), computes N for each approved client, builds `(N, N-1)` and deploys the document with `CreateHostedConfigurationVersion` and `StartDeployment`. | `control_bundle_outbox.py` (`publish`, `current_gateway_head`, `advance_gateway_head`, `_deploy`) |
| 3 | Each interceptor polls the head through `appconfigdata` every 45 s. | `override_reader.py` (`AppConfigDocumentReader`, `POLL_SECONDS`) |
| 4 | Request: `_admit` computes N from its own approved configuration and the head's `enforced`, once for each enforced bundle (`_current_versions`). N must be in `versions`. | `shared_gateway.py` (`_admit`, `_current_versions`) |
| 4 | Response: `_settle` reads the version the route was admitted under (`configuration_digest`). N settles normally. N-1 settles with the outcome forced to UNKNOWN, so the full hold stays charged. | `shared_gateway.py` (`_settle`) |
| 5 | The client calls the AgentCore Gateway. The Gateway calls the interceptors at REQUEST and RESPONSE. | `shared-services.yaml` (`InterceptorConfigurations`) |

### Failure codes

All codes use the catalogue code `CONTROL_BUNDLE_INVALID` (`docs/error-table.md`). The reason is in `error.data.reason`.

| Reason | HTTP | When | Source |
| --- | --- | --- | --- |
| `client_version_mismatch` | 409 | Request: the interceptor's N is not in the client's `versions`. | `shared_gateway.py` (`_admit`) |
| `client_version_retired` | 409 | Response: the route's version is neither N nor N-1. | `shared_gateway.py` (`_settle`) |
| `control_state_stale` | 503 | No valid head (or overrides) document was read in 120 s, or the document failed validation. | `override_reader.py` (`current`), `shared_gateway.py` (`_admit`, `_settle`) |

`_admit` checks the binding and the overrides before the version. A missing
client gets 403 `BINDING_QUARANTINED`, not a version error.

## Timing

| Stage | Time | Source |
| --- | --- | --- |
| Head commit to outbox start | Seconds (stream, in order; a failed batch is retried at most 10 times, then the record goes to `ConsoleDeadLetterQueue`) | `console.yaml` (`HeadStream`) |
| AppConfig deployment | Zero-bake: `DeploymentDurationInMinutes` 0, `FinalBakeTimeInMinutes` 0, `GrowthFactor` 100 | `console.yaml` (`ControlBundlePointerStrategy`) |
| Interceptor sees the new head | At its next poll: at most 45 s (15 s to 45 s allowed; AppConfig Data refuses less than 15 s) | `override_reader.py` (`POLL_SECONDS`, `MIN_POLL_SECONDS`) |
| Fail closed | No good poll for `2 * 45 + 30` = 120 s gives 503 `control_state_stale` | `override_reader.py` (`STALENESS_BOUND_SECONDS`) |
| Configuration-only change | `approved-configuration` deploys the pin (zero bake, waits for COMPLETE), then one outbox rebuild; no stack deploy. Interceptors and outbox see the pin within 45 s | `host.py` (`deploy_pin`, `rebuild_gateway_head`), `control_bundle_outbox.py` (`PIN_SOURCE`) |

A bundle or catalog change does not open a mismatch window. Each interceptor
computes N from the `enforced` value of the head it has just read, and that
head already lists the same N. An interceptor that still holds the old head
also still computes the old N. In-flight calls admitted under the old N settle
as N-1 with the full hold. A second change before the call ends retires that
version.

## Where preflight covers it

| Preflight and post-deploy hop | What it proves for versions | CI test |
| --- | --- | --- |
| `3-outbox-env` | The served pin is deployed COMPLETE, equals the register's pin (freshness), and the object it names has that SHA-256. Both sides read this one pin, so both compute the same client digest. | `test_wiring_ci.py::test_handler_environment_is_complete`, `test_handler_requirements.py` |
| `5-gateway-head` | The deployment is COMPLETE and `enforced.bundle_digest` equals the head. | `test_wiring_ci.py::test_the_outbox_and_the_interceptors_read_one_gateway_head` |
| `6-interceptors` | Each function names the same pin profile, and its role can read the pin and the pinned object. Poll interval plus deployment time is within 120 s. | `test_shared_gateway.py::test_the_appconfig_reader_never_asks_for_a_poll_interval_aws_refuses` |
| (no hop) | Version logic | `test_control_bundles.py::test_gateway_head_keeps_n_and_n_minus_1_and_quarantines_new_clients`, `::test_hub_enforce_advances_the_gateway_head_that_exe2_reads`, `test_shared_gateway.py::test_outbox_gateway_head_and_interceptor_agree_and_a_new_bundle_or_catalog_advances_n`, `::test_digest_mismatch_refused_and_pointer_lag_passes_once_head_catches_up`, `::test_row_under_previous_version_settles_and_older_version_is_refused`, `::test_onboarding_a_second_client_does_not_fail_the_first_clients_in_flight_response` |

The hops are in `apps/console/infra/tools/wiring_preflight.py` (stage
`control-delivery`).

## Open points found while writing this page

- No hop compares each client's deployed `versions[0]` with the N the
  interceptors compute. `5-gateway-head` checks only the enforced bundle
  digest. Equality depends on `3-outbox-env` and `6-interceptors` both finding
  the same approved configuration.
- A head that gives the same N drops N-1 (tested on purpose). A spoke head, a
  Guardrail-only change or a re-run during a call admitted under N-1 makes
  that call's response fail with 409 `client_version_retired`.
- A change to the approved configuration alone moves the pin first. The
  interceptors compute the new N at their next poll (at most 45 s), and the
  outbox rebuild that `host.py approved-configuration` starts lists it at its
  next poll plus one deployment. In that window (at most about 1 to 3 minutes)
  a request can get 409 `client_version_mismatch`. The owner accepted this
  trade-off for a separate pin profile (PR #405). Before DR24 the window lasted
  until a second Console `up`.
- Fixed in the control-delivery hardening PR: `current_gateway_head` now reads the deployed version, not the newest hosted one
  (a `shortcut:` comment in `control_bundle_outbox.py`).
- The Gateway head is deployed with the Console stack's
  `ControlBundlePointerStrategy`. The foundation's `GatewayControlStrategy`
  (also zero-bake) is used only for the initial overrides document.
