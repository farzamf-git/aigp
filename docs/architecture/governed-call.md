# Governed call

This page shows one governed call from start to end: a Builder uses Try the
agent in the Console, and the agent answers. The call uses three tokens. The
Builder's own Console access token goes to the Gateway and stops there. The
Gateway calls the Runtime with its own OAuth client-credentials token. The agent
then calls the Gateway again with its own machine-to-machine (M2M) token from
the Token Vault. User attribution is at the Gateway and the REQUEST interceptor;
a custom-header follow-up carries it to the agent.

![Governed call sequence](governed-call.png)

Source: [governed-call.drawio](governed-call.drawio). Exports:
[SVG](governed-call.svg), [PNG](governed-call.png). The diagram describes the
code on `main`; it is not deployment evidence.

## Steps

### A. Builder to the agent (the Builder's Console token, then the Gateway's own token)

1. The Builder signs in to the shared Cognito user pool. The access token has
   the Console client ID, `token_use` `access`, the persona group
   (`cognito:groups`) and the scopes. The persona groups and their scopes are in
   `GroupScopeMappingsJson` in `apps/console/infra/config/np.toml`. Only
   `console-builder` holds `build:test` for Try the agent
   (`apps/console/infra/config/roles.json`).
2. The browser sends `POST /v1/build/try-agent` with the Bearer token. The
   route requires `build:test` in the application scope
   (`apps/console/api/src/aigp_console_api/try_agent_routes.py`).
3. The Console API sends the same token to the Gateway Runtime target
   `POST {Gateway}/{stage}-runtime/invocations`, with a new policy session ID.
   It makes one attempt with a 60-second limit. The Gateway URL and the target
   map come from deployment configuration (`AIGP_TRY_AGENT_GATEWAY_URL`,
   `AIGP_TRY_AGENT_TARGETS`), not from the browser.
4. The Gateway inbound authorizer is `CUSTOM_JWT`. The discovery URL is the
   shared pool issuer. `allowedClients` are the Console client and the agent
   machine client. `allowedScopes` are the Gateway scope and the Console scope.
   A custom claim rule requires `token_use` `access`
   (`apps/console/infra/templates/shared-services.yaml`, resource `Gateway`).
5. The REQUEST interceptor runs
   (`apps/console/api/src/aigp_console_api/providers/aws/shared_gateway.py`,
   `SharedGatewayHost.request`). In this order, it:
   - verifies the token again and requires the exact approved scopes for that
     identity, and an approved route (`_identify`, `_request`, `_http_request`).
     `_identify` writes one log line per verified hop, `Gateway identity
     verified`, through an allowlist: `client_id`, the
     `x-amzn-bedrock-agentcore-policy-session-id` value if the caller sent one,
     and `x-amz-bedrock-agentcore-identity-wat-present: true` if a WAT header
     came in. No token value is logged. An absent session gets no key (PR #399);
   - reads the Control head and the overrides from AppConfig, and refuses a
     binding that is not verified, a paused or disabled target, or a client
     version that is not in the head (`_admit`);
   - applies the Control budget caps (`_budget_policy`);
   - on a model route only, applies the input Guardrail (`_guard`);
   - runs the registered custom interceptor chain (`_custom_chain`);
   - claims the native request ID in the routing table (no replay);
   - places the budget hold (`GatewayFinOpsInterceptor`).
6. The policy engine evaluates the Cedar policies. AWS documents that the
   Gateway runs the REQUEST interceptor before the Cedar policy. The engine mode
   comes from `hardening.toml` `policy_engine_mode`: `LOG_ONLY` in demo and np,
   `ENFORCE` in production (`apps/console/infra/templates/shared-services.yaml`,
   parameter `PolicyEngineMode`). In `LOG_ONLY`, the engine logs each decision
   and denies nothing. In `ENFORCE`, Cedar denies by default, so each target
   needs an `ACTIVE` permit.
   The tool permits are generated, not written by hand (PR #404).
   `policy_routes.client_tool_permits` builds one Cedar permit for each tool
   route that an approved client's agent identity may call and whose Gateway
   target exists (the live `ListGatewayTargets` names; other tools are
   reported as skipped), from the approved configuration, with the SDK's
   `gateway_tool_cedar_policy` (principal `OAuthUser`, matched exactly with
   `principal.id ==` the agent client ID, which is the `sub` of its M2M token).
   `probe_kit.py client-permits` publishes them through the Console policy
   route in the hub scope and keeps every other policy. A new or changed
   permit starts `LOG_ONLY`; the owner shadow-tests it, then activates it with
   `POST /v1/control/policies/activate` (a list, bound to each policy's text
   digest; one 202 operation and no bundle version). Before this, the engine
   `aigp_np_gw_routes` held no policy and logged the Runtime's
   `probe-search-docs___search_docs` call as "No policy applies (denied by
   default)" (np, 2026-11-13).
7. The Runtime target uses `OAUTH` with `CLIENT_CREDENTIALS`
   (`onboarding-agent` `kit/runtime-target.yaml`). The Gateway gets its own
   workload access token from AgentCore Identity, then a token for
   `GatewayRuntimeMachineClient` with scope `aigp-np/runtime` from the Token
   Vault provider `GatewayRuntimeCredentialProvider`
   (`apps/console/infra/templates/shared-identity.yaml`). The Gateway role may
   do this only for that provider and its own workload identity
   (`shared-gateway-execution-role.yaml`, `RuntimeTarget*` statements). The
   Runtime authorizer is `CUSTOM_JWT` on the same issuer. Its `AllowedClients`
   is that machine client only and its `AllowedScopes` is that scope. Its
   `AllowedWorkloadConfiguration` names this Gateway, so a direct call that does
   not go through the Gateway is refused
   (`apps/console/infra/templates/use-case-dedicated-services.yaml`, resource
   `Runtime`). The Builder's own token stops at the Gateway: the Gateway
   authorizer and the REQUEST interceptor check it (steps 4 and 5).
   `JWT_PASSTHROUGH` is refused for this target: it never calls AgentCore
   Identity, so the request has no workload identity chain, and the Runtime
   answers 401 "Transaction token required" (np, 2026-11-12). The rule is in
   `apps/console/infra/resource-requirements/AWS.BedrockAgentCore.GatewayTarget.yaml`
   and `tests/unit/test_deploy_coverage.py` runs it on the kit.

### B. Agent calls back to the Gateway (the agent's M2M token)

8. The Runtime gets a workload access token for the agent's workload identity
   and the inbound caller, the Gateway runtime client
   (`GetWorkloadAccessTokenForJWT`), and gives it to the
   agent code. The agent reads it from `BedrockAgentCoreContext`
   (`onboarding-agent` `src/onboarding_agent/app.py`, `build_agent`).
9. For each Gateway call, the agent signer exchanges the workload access token
   with `GetResourceOauth2Token`, flow M2M, at the provider
   `AIGP_GATEWAY_CREDENTIAL_PROVIDER`, for the scope `AIGP_GATEWAY_SCOPE`
   (`sdk/runtime/src/agentic_harness/shared/identity/integrations/agentcore/token_vault.py`,
   `TokenVaultGatewaySigner`). A missing setting fails closed.
10. The Token Vault gets a `client_credentials` token from Cognito with the
    agent machine client. The client secret goes from Cognito into the Token
    Vault and stays there. The token is valid for 5 minutes and is not stored
    (`apps/console/infra/templates/shared-identity.yaml`, resources
    `AgentMachineClient` and `AgentGatewayCredentialProvider`).
11. The agent calls the `search_docs` tool with the M2M token. Steps 4 to 6 run
    again. The agent identity holds only the tool and model routes, not the
    Runtime route (`apps/console/infra/tools/host.py`,
    `build_approved_configuration`).
12. The Gateway calls the search-docs Lambda target with its own role
    (`GATEWAY_IAM_ROLE`). The function makes one Knowledge Base `Retrieve` call
    (`onboarding-agent` `kit/search-docs.yaml`).
13. The RESPONSE interceptor settles the budget hold, then returns the result
    (`SharedGatewayHost.response`, `_settle`).
14. The agent calls the model on its stage alias,
    `POST /model/{stage alias}/invoke`, with the M2M token. Steps 4 to 6 run
    again, and the REQUEST interceptor applies the input Guardrail.
15. The `GatewayRule` matches only this stage's alias. It sends the request to
    the primary inference target with the real model. On a configured trigger
    (status codes, errors, first-byte timeout), the Gateway tries the secondary
    target. A fallback can occur only before the first response byte. In np, a
    drill alias pins the primary target to a model that it cannot serve, so
    the fallback is tested (`use-case-dedicated-services.yaml`, resources
    `ModelFallbackRule` and `ModelFallbackDrillRule`). The Gateway fails the
    primary inside the Gateway (`UNROUTABLE`, no outbound call), so the
    primary has no provider span; see [Evidence](#evidence-where-each-check-reads-it).
16. The RESPONSE interceptor settles the hold and applies the output Guardrail.

### C. Answer back to the Builder

17. The agent answer goes back through the Gateway. The RESPONSE interceptor
    settles the Runtime route.
18. The Console API returns `TryAgentView` with the answer, the request ID and
    the session ID.

## Refusal points

AIGP codes are in `agentic_harness.core.refusals.REFUSAL_CATALOGUE` and in the
[error table](../error-table.md). AWS errors pass to the Builder unchanged.

| Step | Where | Code (HTTP status) |
|---|---|---|
| 2 | Console API | 401 "An access token is required"; 403 `action_denied` (no `build:test`); 404 no deployed runtime; 503 not configured; 403 `FAULT_INJECTION_REFUSED` (production profile) |
| 3 | Console API | 502 "outcome is unknown" when the Gateway does not reply; the Console never makes up an answer |
| 4, 7 | Gateway and Runtime authorizers | AWS 401 or 403, unchanged |
| 5, 11, 14 | REQUEST interceptor | 403 `ADMISSION_DENIED`; 403 `BINDING_QUARANTINED`; 403 `TARGET_DISABLED`; 409 or 503 `CONTROL_BUNDLE_INVALID`; 403 `BUDGET_EXCEEDED`; `CUSTOM_INTERCEPTOR_DENIED`; 409 `REQUEST_REPLAY`; 503 `SETTLEMENT_UNAVAILABLE` (hold contention) |
| 6 | Policy engine | None in `LOG_ONLY`. In `ENFORCE`, the AWS denial, unchanged |
| 9 | Agent signer | No token, so no Gateway call |
| 14, 16 | Guardrail on a model route | 403 `GUARDRAIL_BLOCKED` (no fallback after a block); 403 `CONTROL_BUNDLE_INVALID` (Guardrail required, none defined) |
| 13, 16, 17 | RESPONSE interceptor | 503 `SETTLEMENT_UNAVAILABLE`; 409 `CONTROL_BUNDLE_INVALID` (`client_version_retired`) |
| 15 | Model targets | When the primary and the secondary both fail, the AWS error, unchanged |

## Preflight checks

The `agentcore-wiring` stage of
`apps/console/infra/tools/wiring_preflight.py` reads the live inbound and
outbound wiring. All its calls are read-only.

| Check | Steps | What it checks |
|---|---|---|
| `gateway-inbound` | 1, 4, 11, 14 | Gateway `READY`; `CUSTOM_JWT` on the shared pool issuer; `allowedClients` equal the identity stack's two clients; the scopes are scopes of the pool resource server; the persona groups exist |
| `runtime-inbound` | 7 | Each stage Runtime `READY`; `CUSTOM_JWT` on the same issuer; `allowedClients` is the Gateway runtime client only and `allowedScopes` its scope |
| `gateway-targets` | 7, 12, 15 | Each target `READY`; the Lambda function exists and its resource policy names this Gateway; the Runtime endpoint is `READY`; inference profiles `ACTIVE` with model access; the Gateway role is simulated on each run-time ARN and foundation model |
| `interceptor-versions` | 5, 13, 16, 17 | The interceptor versions that the Gateway pins are the interceptor stack outputs, they exist, and the Gateway role can invoke them |
| `runtime-outbound` | 8, 9, 10, 14 | Token Vault provider `READY` and its secret readable by the Runtime role; the workload identity exists; the M2M client has `client_credentials` and the Gateway scope; Memory and Knowledge Base `ACTIVE`; Guardrail `READY` on the use-case key with its key grant; role grants on exact ARNs |
| `policy-engine` | 6 | The Gateway engine ARN and mode equal the Console `AIGP_POLICY_ENGINE`; in `ENFORCE`, an `ACTIVE` permit names each target |
| `client-permits` | 6, 11 | Each generated client tool permit (`policy_routes.client_tool_permits`) is on the engine with status `ACTIVE` and `enforcementMode` `ACTIVE`, in either Gateway mode (PR #404) |

## Evidence: where each check reads it

In plain words: the call itself does not say which model answered or which
session it ran in. The acceptance checks read that afterwards from the
Gateway's traces and the interceptor's log, and both arrive some minutes after
the call. So each check waits up to its deadline before it reports UNKNOWN.

| Check (`np_acceptance.py`) | Reads | What must be there |
|---|---|---|
| `policy-session` | The REQUEST interceptor log group: the `Gateway identity verified` lines that carry the policy-session header | The first call's session ID, and no other session value on that hop |
| `fallback` | The Gateway spans in CloudWatch Transaction Search (`aws/spans`), by trace (PRs #399, #404) | The drill rule resolved the primary target (`aws.agentcore.gateway.resolved_target_name`) or the primary has a failed provider span, and the secondary is the one provider span with 200 |

The vended Gateway `APPLICATION_LOGS` group holds policy decisions only, no
routing records, so the fallback check no longer reads it. Log and trace
ingestion takes minutes: both checks wait up to
`np.toml [np_acceptance.deadlines_seconds] evidence` (900 s) and report
UNKNOWN, never PASS, when the evidence does not arrive in time.

## AWS references

- [Get workload access token](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/get-workload-access-token.html)
- [Gateway outbound authorization (Runtime targets: OAuth client credentials)](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-outbound-auth.html)
- [Runtime allowedWorkloadConfiguration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-oauth.html)
- [Using interceptors with Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-interceptors.html)
- [Test a policy in LOG_ONLY mode](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-test-a-policy.html)
- [Gateway model fallback](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-rules-fallback.html)
- [Interceptor and Cedar policy order (AWS blog)](https://aws.amazon.com/blogs/machine-learning/secure-ai-agents-with-policy-and-lambda-interceptors-in-amazon-bedrock-agentcore-gateway/)
