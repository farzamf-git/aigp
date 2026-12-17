# Gateway interceptors

![AIGP shared Gateway interceptors](gateway-interceptors.png)

Source: [gateway-interceptors.drawio](gateway-interceptors.drawio) (SVG:
[gateway-interceptors.svg](gateway-interceptors.svg)). Open the `.drawio` file
in draw.io to edit it, then export the PNG and SVG again.

The shared AgentCore Gateway runs four AIGP Lambda functions. They are defined
in `apps/console/infra/templates/shared-interceptors.yaml`. All four use the
same code package (`aigp_console_api.providers.aws.shared_gateway`) and the
same approved configuration. Each function is called through a numeric Lambda
version, never `$LATEST`.

In plain words: the functions hold their code, not their settings. The list of
approved clients, tools and tables is read while they run, from one pin that
one command writes. So a settings change publishes no new function version and
needs no stack deploy; only a code change does.

- A version's `Description` is the function's `CodeSha256` (DR24 A2, PR
  #405), so a new version is published only when the code changes. A change to
  a function's environment alone needs a code roll.
- Each function has a `live` alias on the version the stack publishes
  (T1.4). The Gateway, its EventBridge rules, the SQS mapping and the invoke
  permissions name the alias. A code roll publishes a version and moves the
  alias; the old versions are retained.
- `np-gw-role-final` grants the Gateway role `lambda:InvokeFunction` on the
  qualifiers of the two interceptor functions (`<function>:*`, DR35), which
  covers the aliases, and `np-gw-foundation-final` names the aliases once. A
  code roll so leaves both finals unchanged; the next Gateway call runs the
  new version.
- What an interceptor roll and a hook-up roll are, step by step: see
  [What a roll is](deploy-readiness.md#what-a-roll-is).

| Function | Handler | Trigger | Limits |
|---|---|---|---|
| RequestFunction | `request_handler` | Gateway `REQUEST` interception point, request headers passed | 30 s, 8 concurrent |
| ResponseFunction | `response_handler` | Gateway `RESPONSE` interception point | 60 s, 8 concurrent |
| ObservationFunction | `observation_handler` | SQS observation queue (batch 10), and an EventBridge rule every 5 minutes | 30 s, 2 concurrent |
| ReconcileFunction | `reconciliation_handler` | EventBridge rule every 5 minutes | 300 s, 1 concurrent |

AgentCore Gateway allows at most one `REQUEST` and one `RESPONSE` interceptor
per Gateway ([Using interceptors with Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-interceptors.html)).
The Gateway resource in `apps/console/infra/templates/shared-services.yaml`
sets them in `InterceptorConfigurations`.

## What the interceptors read

The diagram shows these inputs without arrows, because each step reads them
as it needs them.

| Input | What it holds | Owner | Code |
|---|---|---|---|
| AWS AppConfig, Gateway head profile | Per client: binding (`verified` or `quarantined`), the allowed client versions (N, and N-1 during the pointer lag), Guardrails, custom interceptors, budget rules and Gateway caps | Control. The Console outbox Lambda deploys it (`control_bundle_outbox.py`). | `override_reader.GatewayHead` |
| AWS AppConfig, Gateway overrides profile | Pause, credential revoke and route disable overrides | Execution. The Executor's Pause deploys it. | `override_reader.GatewayOverrides` |
| AWS AppConfig, approved-configuration profile | The pin: bucket, key, version and SHA-256 of the approved configuration object (`ApprovedConfigurationPin`), in the Gateway control application. No stack parameter holds it. | `host.py approved-configuration`, the only writer; the live-state register records the same pin for tools (DR24 A1) | `platform_onboarding.configured_reference`, `override_reader.ApprovedConfigurationPin` |
| Amazon S3, approved configuration | The clients, tools, prices, table ARNs, issuer, account and Region. The object is the one the pin names; its size, version and SHA-256 are checked on every load. | Build and Control approval of the content | `platform_onboarding.load_configuration` |
| Amazon DynamoDB | The routing table (one row per native request ID), the per-client budget ledger with its outbox, the shared ledger (account and LoB counters), the correlation table and the observation projection table | Execution | `shared_gateway.configured_host` |
| AWS KMS | The platform key encrypts the log groups, the SQS queues and the tables. The use-case key encrypts each Guardrail; the roles can decrypt it only through Bedrock (`kms:ViaService`). | KMS module (`apps/console/infra/kms-access-matrix/`) | `shared-interceptors.yaml` role policies |
| Amazon Bedrock Guardrails | `ApplyGuardrail` on model routes, on the input and on the output | Control resolves which Guardrails apply | `shared_gateway.SharedGatewayHost._guard` |

The AppConfig readers (`override_reader.py`) poll the head, the overrides and
the pin every 45 s
(`POLL_SECONDS`). AppConfig Data refuses a poll interval below 15 s
(`MIN_POLL_SECONDS`). If no valid document was read in the last 120 s
(`STALENESS_BOUND_SECONDS`, two polls plus 30 s), or the deployed document
fails validation, every call is refused. When the pin moves,
`shared_gateway.configured_host` builds the host again from the new object. The functions emit the poll age as
the metric `AIGP/SharedGateway OverridePollAgeSeconds`. The alarm
`OverridePollAgeAlarm` goes off above 60 s.

The table names and the approved configuration come only from the approved
artifact. A request body cannot select an application, ledger, table, price
or credential.

## Native Gateway checks

These checks are AgentCore Gateway features. AIGP configures them; the
interceptors do not run them.

- Inbound authorizer: `CUSTOM_JWT` on the shared Cognito issuer, with allowed
  clients, allowed scopes and the claim `token_use = access`
  (`shared-services.yaml`).
- Policy engine (Cedar): attached in `PolicyEngineConfiguration`. The mode
  comes from `production/hardening.toml` `policy_engine_mode`: `LOG_ONLY` in
  demo, `ENFORCE` in production. In `LOG_ONLY` mode the engine evaluates each
  action and adds traces, but does not enforce the decision
  ([GatewayPolicyEngineConfiguration](https://docs.aws.amazon.com/bedrock-agentcore-control/latest/APIReference/API_GatewayPolicyEngineConfiguration.html)).
  The engine denies by default. One Cedar permit per approved client tool
  route is generated from the approved configuration
  (`policy_routes.client_tool_permits`) and published by `probe_kit.py
  client-permits`; each starts `LOG_ONLY` and the owner activates it after a
  shadow test (PR #404). Preflight hop `client-permits` checks each is ACTIVE
  and enforced.
- Model fallback: one GatewayRule per stage, from the hub catalog. A fallback
  can occur only before the Gateway sends the first byte of the response
  ([GatewayRule Fallback](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-bedrockagentcore-gatewayrule-fallback.html)).
  The agent calls only its primary model.

## Request interceptor

`SharedGatewayHost.request` runs these steps in order. Every refusal comes
before any routing claim or budget hold.

| Step | What it does | Refusal (HTTP status, code, reason) |
|---|---|---|
| 1 Admission | Verifies the access token again (RS256, issuer, `token_use`, lifetime) and requires the exact scopes of the approved client or agent client. Writes one allowlisted log line per verified hop (`Gateway identity verified`: `client_id`, the policy-session header value if sent, `...-wat-present: true` if a WAT header came in; never a token value). Checks the MCP envelope or the HTTP route, and the tool arguments against the approved schema. | 403 `ADMISSION_DENIED` |
| 2 Control state | Reads the Gateway head and overrides. Requires a verified binding, no blocking override, and a client version that is in the head. | 503 `CONTROL_BUNDLE_INVALID` (`control_state_stale`); 403 `BINDING_QUARANTINED`; 403 `TARGET_DISABLED`; 409 `CONTROL_BUNDLE_INVALID` (`client_version_mismatch`) |
| 3 Budget policy | Builds the policy from the Control caps and four budget levels (account, LoB, use case, agent). A session level is a native temporal policy, never an AIGP hold. | 409 `CONTROL_BUNDLE_INVALID` (`gateway_budget_undefined`, `budget_rules_invalid`, `session_budget_requires_temporal_policy`); 403 `ADMISSION_DENIED` (`single_request_limit_exceeded`) |
| 4 Guardrail on input | On a model route, calls `ApplyGuardrail` for each resolved Guardrail. | 403 `GUARDRAIL_BLOCKED`; 403 `CONTROL_BUNDLE_INVALID` (`guardrail_required_undefined`) |
| 5 Custom chain | Runs the registered hub, then spoke, custom interceptors. A changed body passes steps 1 and 4 again. | 403 `CUSTOM_INTERCEPTOR_DENIED` |
| 6 Correlation | Claims the native request ID in the routing table, and the client RPC alias in the correlation table. | 409 `REQUEST_REPLAY` |
| 7 Budget hold | Places one hold per priced component in one ledger transaction and writes the correlation row. | 403 `BUDGET_EXCEEDED`; 503 `SETTLEMENT_UNAVAILABLE` (`budget_hold_contention`) |

Any other failure is refused with 403 `ADMISSION_DENIED`
(`admission_unavailable`). Every refusal answers with the caller's JSON-RPC
id, the native request ID and the `traceparent`.

## Response interceptor

`SharedGatewayHost.response` runs these steps:

1. If the target returned an error, release the holds when the call was not
   dispatched, and keep the full hold when it was. The AWS error passes
   through unchanged.
2. Read the head again. The call's client version must be N or N-1. Refusals:
   503 `CONTROL_BUNDLE_INVALID` (`control_state_stale`), 409
   `CONTROL_BUNDLE_INVALID` (`client_version_retired`). A call on N-1 keeps
   its full hold.
3. Settle the holds and write the outbox event in one ledger transaction. If
   settlement cannot be proved: 503 `SETTLEMENT_UNAVAILABLE`.
4. On a model route, call `ApplyGuardrail` on the output: 403
   `GUARDRAIL_BLOCKED`.
5. Run the custom response chain. Filter `tools/list` to the approved tools.
6. Send the observation message to the SQS queue, after the answer.

## Observation and reconciliation

- ObservationFunction reads the SQS observation queue and writes each settled
  request into the observation projection table. The write is idempotent. A
  message that fails five times goes to the dead-letter queue, and an alarm
  goes off. An EventBridge rule every 5 minutes also sweeps the outbox rows
  whose SQS message was lost (`sweep-observation-outbox`, limit 100).
- ReconcileFunction runs every 5 minutes (`reconcile-expired`, limit 100). It
  settles the expired budget holds of each client conservatively, so a hold
  whose response never arrived is not lost. An error alarm goes off when a run
  fails.

## Related

- [Gateway interceptor environment](../gateway-interceptor-environment.md):
  every environment variable of the four functions.
- [Error table](../error-table.md): every refusal code.
- [Platform planes page](../platform-planes.html).
