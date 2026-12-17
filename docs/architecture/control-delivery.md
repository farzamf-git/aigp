# Control → Execution delivery

This page shows how one Control publish in the Console reaches the shared
Gateway interceptors. It also shows the single owner of each value and where
the `control-delivery` check runs for each hop. The facts come from `main` on
2026-11-13, after DR24 (PRs #398, #401, #404, #405). Each row names the file
that holds the fact.

![Control to Execution delivery](control-delivery.png)

Sources: [control-delivery.drawio](control-delivery.drawio) (editable),
[control-delivery.svg](control-delivery.svg), [control-delivery.png](control-delivery.png).

## The path in plain words

A Control change becomes a signed record. The Console writes it once, and a
worker (the outbox) turns it into the one document the Gateway functions
enforce. The list of approved clients, tools and tables (the approved
configuration) is a separate file. Its pin (which file, which version, which
checksum) is no longer baked into any stack: one command writes the pin to
one AppConfig profile, and the Gateway functions and the outbox read it while
they run. So a configuration change needs no stack deploy. If a function
cannot read a fresh pin or head, it refuses every call rather than guess.

## The path in one paragraph

A Control author activates a draft. The Console API signs the bundle with KMS
and writes its objects to S3, create-only. Then it commits the head item in
DynamoDB. That commit is the only commit point. The table stream starts the
outbox function. For each stream batch the outbox makes one Gateway head write:
it deploys the pointer (a cache of the head) and one rebuilt Gateway head (what
the interceptors enforce), after it checks each document against its schema,
the AppConfig size limit and the 64-client cap. The approved configuration that
both sides use is named by a pin in the `approved-configuration` AppConfig
profile; `host.py approved-configuration` is its only writer. The interceptors
poll the Gateway head, the overrides and the pin every 45 s, and the outbox
polls the pin the same way. If a document is older than 120 s, the
interceptors refuse every call with 503 `control_state_stale`. Executor Pause
takes a separate, shorter path to the overrides document.

## Hops

The numbers match the numbered circles in the diagram.

| Hop | What happens | Source |
| --- | --- | --- |
| 1 | The Console API calls `head_record` from the activate route `POST /v1/control/drafts/{draft_ref}/activate`. The catalog, policy, Guardrail and spoke publishes call it too. | `apps/console/api/src/aigp_console_api/control_routes.py`, `control_bundles.py` (`ControlBundlePublisher.head_record`) |
| 2 | The publisher writes each file to `control-bundles/<sha256>.json` with `IfNoneMatch="*"` on a versioned bucket. An existing key is reused only if its bytes are equal. It writes the envelope last. The envelope is signed with `alias/aigp-control-bundle-signing` (ECC_NIST_P256, SIGN_VERIFY). | `control_bundles.py` (`S3CreateOnlyStore`, `AliasKmsSigner`), `apps/console/infra/templates/console.yaml` (`ControlBundleBucket`, `ControlBundleSigningKey`) |
| 3 | The caller commits the head item (pk `control-bundle-head`, sk the scope) with a CAS in the same `commit_records` transaction as the activation. A crash before this leaves only unreferenced objects. | `control_bundles.py` (`HEAD_KIND`, module docstring) |
| 4 | The table stream (`NEW_IMAGE`) starts `ControlBundleOutboxFunction` through the event source mapping `HeadStream`: filter on pk `control-bundle-head`, `BatchSize` 10 (one batch is one Gateway head version), `TRIM_HORIZON`, `MaximumRetryAttempts` 10 with `BisectBatchOnFunctionError` and `ReportBatchItemFailures`, on-failure destination `ConsoleDeadLetterQueue`, reserved concurrency 1. A failure raises (or reports the first bad record), so Lambda retries from that record in order and the head never moves back; a record that still fails goes to the dead-letter queue, so it cannot block the shard. | `console.yaml` (`ControlBundleOutboxFunction`), `apps/console/api/src/aigp_console_api/providers/aws/control_bundle_outbox.py` |
| 5 | For a hub head, the outbox deploys the newest head of the batch as the AppConfig pointer (profile `control-bundle-head`, JSON_SCHEMA validator in draft-04, zero-bake strategy), then sends `control.bundle.published` to the Console event bus. | `control_bundle_outbox.py` (`publish`, `_deploy`), `console.yaml` (`ControlBundlePointerProfile`, `ControlBundlePointerStrategy`), `control_bundles.py` (`appconfig_pointer_schema`) |
| 6 | The outbox builds the Gateway head (`aigp.gateway-head.v2`; v1 during the DR24 A5 roll) once per batch (`rebuild_gateway_head`, DR24 A3) from the head and from the approved configuration that the pin names. It reads the pin at run time from the `approved-configuration` profile (`AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION`, `_ENVIRONMENT`, `_PROFILE`; `platform_onboarding.configured_reference`), then the S3 object with the same size, version and SHA-256 checks as the interceptors. It copies that pin (key, version, SHA-256) into the head (`approved_configuration`, DR24 A5), so the interceptors load the configuration and its versions from one document. Each client gets version N first and keeps N-1. A new client starts quarantined. Before any AppConfig write, `gateway_document()` round-trips the head and the overrides through their schema and refuses a document over 2,000,000 bytes (`GatewayDocumentRejected`); more than 64 clients raises `GatewayHeadClientCapExceeded` before anything is built. The outbox deploys the document to the `gateway-head` profile with the zero-bake strategy, and only when it changed. | `control_bundle_outbox.py` (`publish_batch`, `rebuild_gateway_head`, `gateway_document`, `APPCONFIG_HOSTED_MAX_BYTES`), `platform_onboarding.py`, `apps/console/infra/templates/shared-services.yaml` (`GatewayHeadProfile`) |
| 7 | The Request, Response and Reconcile interceptors poll the Gateway head, the overrides and the approved configuration pin through `appconfigdata` every 45 s (AppConfig Data minimum 15 s). The staleness bound is `2 * 45 + 30` = 120 s. A stale or invalid document makes every call fail with 503 `control_state_stale`; a stale or invalid pin fails closed. When the pin moves, `shared_gateway.configured_host` builds the host again from the new object. | `apps/console/api/src/aigp_console_api/providers/aws/override_reader.py` (`POLL_SECONDS`, `STALENESS_BOUND_SECONDS`, `MIN_POLL_SECONDS`), `shared_gateway.py` (`_admit`), `apps/console/infra/templates/shared-interceptors.yaml` |
| 8 | Overrides path. The Executor calls `POST /v1/execute/pause` (needs `execute:resilience` in the exact routing scope). The Console records the override (CAS, idempotent), then deploys every unexpired override as one `GatewayOverrides` document to the `gateway-overrides` profile. A hosted Console with no publisher refuses with 503. The interceptors refuse a paused client with `TARGET_DISABLED`. | `apps/console/api/src/aigp_console_api/executor_routes.py`, `providers/aws/override_publisher.py`, `shared-services.yaml` (`GatewayOverridesProfile`, `GatewayOverridesInitial`) |
| 9 | Pin path (DR24 A1, PR #405). `host.py approved-configuration` uploads the approved configuration create-only to `approved-platform/onboarding/<sha256>.json` in the Console manifest bucket, reads its version and SHA-256 back, deploys the pin (bucket, key, version, SHA-256; `override_reader.ApprovedConfigurationPin`) as one hosted version of the `approved-configuration` profile in the Gateway control application, waits for COMPLETE, records it in the live-state register (`artifacts.approved-configuration`) and sends one rebuild event (`aigp.approved-configuration`). The outbox raises until its own reader has polled that pin, so Lambda's async retries carry the rebuild through. Same content (source revision aside): `unchanged`, nothing is uploaded. If the new configuration names a table the deployed interceptor IAM does not grant, the pin is recorded but not served, and the command names the interceptor step to run first. | `apps/console/infra/tools/host.py` (`approved_configuration`, `deploy_pin`, `rebuild_gateway_head`, `interceptor_authority_gaps`), `shared-services.yaml` (`GatewayApprovedConfigurationProfile`), `control_bundle_outbox.py` (`PIN_SOURCE`) |

## Single owner of each value

Control defines, Execution enforces, and the live-state register owns live IDs
(`apps/console/infra/config/value-owners.yaml`,
`apps/console/infra/tools/live_state.py`). Every other place reads the value
from its owner.

| Value | Owner | Read by |
| --- | --- | --- |
| Bundle content, digest and head version | Control: the Console publish (`control_bundles.py`) | Outbox, pointer, Gateway head |
| Hub scope ref (`AIGP_CONTROL_HUB_SCOPE_REF`) | Control: the hub file, `hub:scope_ref` (`apps/console/infra/config/np.toml`) | Outbox |
| Signing key ARN | Register: Console stack output `ControlBundleSigningKeyArn` | Head item (`signing_key_arn`), hop `1-publish` |
| Pointer application, environment, profile, strategy | Console stack resources (`!Ref` in `console.yaml`) | Outbox |
| Gateway head and overrides application, environments, profiles | Register: `aigp-np-gw-foundation` outputs (`np.toml` `platform_from_outputs`) | Outbox, interceptors, Console API |
| Approved configuration pin (bucket, key, version, SHA-256) | `host.py approved-configuration`, the only writer, into the `approved-configuration` AppConfig profile; the register records the same pin for tools (`artifacts.approved-configuration`) | Interceptors and outbox at run time (no stack parameter, no `parameter:` copy); hop `3-outbox-env` compares the served pin with the register |
| Pin profile IDs | Register: `aigp-np-gw-foundation` outputs `GatewayApprovedConfigurationEnvironmentId`, `GatewayApprovedConfigurationProfileId` | Interceptor stack and Console stack parameters |
| Overrides document | Control: the Executor's override records (`executor_routes.py`) | Interceptors |
| Poll interval and staleness bound | Execution: `override_reader.py` | Interceptors, hop `6-interceptors` |

## Where the control-delivery check runs

The `control-delivery` stage has twelve read-only hops in
`apps/console/infra/tools/wiring_preflight.py`. `host.py` runs the stage in the
preflight of each step that deploys the `console`, `gateway_foundation` or
`gateway_interceptors` stack, and again after the step (post-deploy verify).
You can also run it alone with `host.py control-delivery --environment np`. The
CI tests prove what the repository alone can prove, with no AWS call.

The stage is in report mode now
(`apps/console/infra/iam-catalog/preflight-modes.yaml`: `control_delivery: {mode: report}`).
Preflight and post-deploy print each finding but do not block until the
stage is calibrated.

| Diagram hop | Preflight and post-deploy hop | CI test |
| --- | --- | --- |
| 1 to 3 | `1-publish`: head item, one version of each pinned object with an equal SHA-256, versioned bucket, SIGN_VERIFY key equal to the Console output, register head equal to the table | `test_control_bundles.py` |
| 4 | `2-stream`: one enabled mapping on the table stream, filtered to the head, `IteratorAge` within the limit; `mapping-poison`: bounded retries and an on-failure destination | `test_wiring_ci.py::test_the_outbox_stream_mapping_filters_the_head_and_the_table_streams_it` |
| 4 to 6, 9 | `3-outbox-env`: each name the outbox reads (direct and indirect) is set and equals its owner; the pin is deployed COMPLETE, equals the register's pin (freshness, `pin-register`), and the object it names exists with that SHA-256 | `test_wiring_ci.py::test_handler_environment_is_complete`, `::test_the_reach_finds_the_indirect_read_of_359`, `::test_the_outbox_hub_scope_ref_resolves_non_empty`, `test_handler_requirements.py` |
| 5 | `4-pointer`: draft-04 validators, latest deployment COMPLETE, content equal to the head | `test_wiring_ci.py::test_every_appconfig_validator_is_valid_draft_04`, `test_control_bundles.py::test_template_wires_key_bucket_stream_and_zero_bake_pointer` |
| 6 | `5-gateway-head`: deployment COMPLETE, enforced bundle digest equal to the head | `test_wiring_ci.py::test_the_outbox_and_the_interceptors_read_one_gateway_head` |
| 7 | `6-interceptors`: each function names the foundation IDs, including the pin profile; each role holds its IAM catalog actions on the head, overrides and pin configuration ARNs and the pinned object; poll plus deployment time is within 120 s | `test_wiring_ci.py::test_handler_environment_is_complete`, `test_shared_gateway.py::test_the_appconfig_reader_never_asks_for_a_poll_interval_aws_refuses` |
| 8 | `7-overrides`: the Console API and the interceptors name one overrides profile; draft-04 validators; the API role can create and deploy on it | `test_wiring_ci.py::test_the_outbox_and_the_interceptors_read_one_gateway_head` |
| 6 to 7 | `9-versions`: each approved client's N, computed with `shared_gateway.client_versions` from the pinned approved configuration and the head's `enforced`, is in the head's `versions` |
| 8 | `10-scopes` (PR #404): the approved client's routing scope is a Console scope record in the Console's security domain, and every group whose role has `execute:resilience` is granted it | `test_wiring_preflight.py` | `test_wiring_preflight.py::test_a_gateway_head_without_the_interceptors_version_fails_9_versions`, `test_shared_gateway.py::test_outbox_gateway_head_and_interceptor_agree_and_a_new_bundle_or_catalog_advances_n` |
| 4 to 6 | `11-dead-letters` (DR25): `ControlBundleOutboxDeadLetterQueue` is empty. Family `outbox_dead_letters` only reports; the fix is `host.py rebuild-head` (runbook np-live-batch-1.md "Rebuild the Gateway head") | `test_wiring_preflight.py::test_a_dead_lettered_outbox_record_reports_the_rebuild_and_never_blocks`, `test_control_bundles.py::test_the_operator_rebuild_derives_the_gateway_head_from_the_committed_hub_head` |
| none | `12-console-siblings` (#821): every other stack coded from a Console bundle artifact (hook-up, test call, provisioning, Gateway operator on `hookup-task`; the interceptors) runs the `CodeSha256` Console `up` just recorded. Console `up` does not roll them; the finding names `host.py roll-artifact` or the `stack-step`. Family `console_siblings` reports in demo and blocks when the Console's `HardeningMode` is production | `test_wiring_preflight.py::test_821_a_console_sibling_stack_off_the_candidate_artifact_names_its_roll` |

After `host.py up`, `roll-artifact` and each `stack-step` on a Control or
Execution stack, `host.py` also runs one governed call (Try the agent as the
builder test user, `np_acceptance.smoke`). It prints `SMOKE PASS`, or
`SMOKE REPORT` with the status, the refusal code and the hop that likely broke,
or `SMOKE UNKNOWN` when the call could not be made. It never fails the deploy.
Run it alone with `host.py smoke --environment np`.

The Gateway head has one writer, `rebuild_gateway_head`
(`control_bundle_outbox.py`). A stream batch, a finished hook-up run
(`HookupBindingRefreshRule`), a Console stack update (`GatewayHeadRebuildRule`)
and a new pin (`host.py approved-configuration`) each rebuild the whole
document from its sources and deploy it only when it changed. Both EventBridge
rules retry 8 times within 1 hour, then send the event to the existing
`ConsoleDeadLetterQueue` (one queue-policy statement per rule, `aws:SourceArn`
that rule). The stream mapping retries a failed batch at most 10 times,
bisects it and reports the first bad record; a record that still fails goes
to the same queue, which `ConsoleWorkerDeadLetterAlarm` watches (PR #398).

## What broke on 2026-11-12

| PR | Hop | Cause | Fix |
| --- | --- | --- | --- |
| #343 | 4 to 5 (outbox environment) | `ControlHubScopeRef` defaulted to empty and `host.py up` did not supply it. The outbox failed on every head. | `np.toml` reads it from the hub file (`hub:scope_ref`); `test_handler_requirements.py` checks it. |
| #345 | 5, 6 and 8 (AppConfig writes) | AppConfig authorizes `CreateHostedConfigurationVersion` and `StartDeployment` on the application ARN too. The outbox was denied on `application/<id>`. | `console.yaml` adds the application ARN to the pointer, `AdvanceGatewayHead` and `DeployGatewayOverrides` statements. |
| #358 | 5 (pointer validator) | Pydantic wrote `exclusiveMinimum` as a number (draft 2020-12). AppConfig builds the validator as draft-04 and refused every `StartDeployment` ("Could not build JSON schema"). | `appconfig_pointer_schema` converts bounds to draft-04; a test checks every validator against the draft-04 meta-schema. |
| #359 | 6 (approved configuration reference) | The Console stack had empty `OnboardingConfiguration*`. The outbox reads the approved configuration two imports away from its handler and failed closed (`incomplete_reference`), so the Gateway head never advanced. | At the time: the outbox took the interceptors' approved configuration through its own Console parameters. Since DR24 A1 (PR #405) those parameters are deleted and both sides read the one pin at run time. |
| #377 follow-up (this PR) | 6 (Gateway head) | The head is derived from the Control heads, the approved configuration and the hook-up bindings, but each trigger updated only part of it. After a new approved configuration, the head kept versions computed under the previous one: every call got 409 `client_version_mismatch` until a manual hub republish. | One idempotent `rebuild_gateway_head` for every trigger, plus `GatewayHeadRebuildRule` on the Console stack update; hop `9-versions`. |
| #381 | 7 (interceptor KMS) | The routing table uses the Gateway key, not the Console key; the interceptor roles had no `kms:Decrypt` on it, so admission failed (403 `ADMISSION_DENIED admission_unavailable`). The run-time preflight skipped the conditioned key grants. | The roles get each table's key through DynamoDB; the run-time preflight now simulates `kms:ViaService` grants and the key of every table, queue and bucket a role reaches. |
| #364 | 7 (poll interval) | The readers asked for a 10 s poll. AppConfig Data refuses less than 15 s, and the reader hid the error, so every governed call got 503 `control_state_stale`. | The interval is now at least 15 s (the owner later set 45 s), poll failures are logged, and a test reads the minimum from the AWS model. |

## Open points found while writing this page

- No `control-delivery` hop simulates the outbox role (`ControlBundleOutboxRole`). Hop `7-overrides` simulates only the Console API role. The #345 failure was on the outbox role, so preflight would not catch it on the pointer or Gateway head writes.
- `test_wiring_ci.py` (`OPTIONAL`) still says `AIGP_GATEWAY_APPCONFIG_POLL_SECONDS` "defaults to 10 s (5 to 15 allowed)". The code now defaults to 45 s and allows 15 s to 45 s.
- After a configuration change the pin moves first and the outbox rebuild follows; until the rebuilt head is served (about 1 to 3 minutes) calls can get 409 `client_version_mismatch` (owner-accepted trade-off of a separate pin profile, PR #405).
