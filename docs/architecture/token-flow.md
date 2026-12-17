# Token flow

This page shows the tokens of one governed call, who mints each one and who
checks it. The facts come from `main` on 2026-11-12. Each row names the file
that holds the fact. The step-by-step call is in [governed-call.md](governed-call.md).

![Token flow](token-flow.png)

Sources: [token-flow.drawio](token-flow.drawio) (editable),
[token-flow.svg](token-flow.svg), [token-flow.png](token-flow.png).

## The story

| Role | Real thing |
| --- | --- |
| Visitor | The Builder in the Console browser |
| Pass office | The shared Cognito user pool (`aigp-np-identity`) |
| Visitor pass | The Builder's Console access token (20 minutes) |
| Reception desk | API Gateway JWT authorizer and the Console API |
| Front-desk guard | The Gateway inbound authorizer (`CUSTOM_JWT`) |
| Inspector | The REQUEST interceptor (it checks the exact rights and the Control rule sheet) |
| Agent's room door | The Runtime inbound authorizer |
| Building badge | The agent's workload identity |
| Key safe | The Token Vault (OAuth2 credential provider) |
| Front desk's own pass | The Gateway runtime M2M access token (`GatewayRuntimeMachineClient`, 5 minutes) |
| Staff card | The agent's M2M access token (5 minutes) |

1. The Builder signs in at the pass office and gets a visitor pass.
2. Reception checks the pass and checks that the Builder may test agents.
3. Reception sends the same pass to the front-desk guard. The guard checks it
   against the guest list. The inspector checks the exact rights. The visitor
   pass stays at the front desk: the desk records who the visitor is.
4. The front desk takes its own pass from the key safe and takes the request to
   the agent's room. The door opens only for that pass.
5. The agent wears a building badge.
6. The agent shows the badge at the key safe. The safe gives a staff card that
   is good for 5 minutes. The master key never leaves the safe.
7. The agent shows the staff card to the same guard and inspector.
8. They let the agent into the tool and model rooms that its card allows.

## The technical version

### Tokens

| Token | Issuer | Audience and claims | Carried by | Validated where | Source |
| --- | --- | --- | --- | --- | --- |
| Console user access token | Shared pool, client `BrowserClient` (code flow), 20 min, refresh 1 day rotated | `client_id` = `BrowserClient`, `token_use` `access`, scope `aigp-np/console`, `cognito:groups` | Browser to Console API; Console API to Gateway | API Gateway `ConsoleJwtAuthorizer`; `auth.py`; Gateway `CUSTOM_JWT`; REQUEST interceptor | `shared-identity.yaml` (`BrowserClient`), `console.yaml` (`ConsoleHttpApi`), token catalog `console-user-access-token` |
| Workload access token | AgentCore Identity, for the stage Runtime's workload identity and the inbound caller (the Gateway runtime client, not the Builder) | Opaque; names the workload and that caller | Runtime to the agent code (`BedrockAgentCoreContext`) | AgentCore Identity (on the exchange) | Token catalog `runtime-workload-access-token`, `use-case-dedicated-services.yaml` (`RuntimeRole`) |
| Agent M2M access token | Shared pool, client `AgentMachineClient` (`client_credentials`), 5 min, never stored | `client_id` = `AgentMachineClient`, `token_use` `access`, scope `aigp-np/invoke` | Agent to Gateway (Bearer) | Gateway `CUSTOM_JWT`; REQUEST interceptor (`agent_client`) | `shared-identity.yaml` (`AgentMachineClient`, `AgentGatewayCredentialProvider`), token catalog `agent-gateway-machine-access-token` |
| Gateway runtime M2M access token | Shared pool, client `GatewayRuntimeMachineClient` (`client_credentials`), 5 min, never stored | `client_id` = `GatewayRuntimeMachineClient`, scope `aigp-np/runtime` | Gateway to Runtime (`OAUTH` target, minted by AgentCore Identity with the Gateway's workload access token) | Runtime `CUSTOM_JWT` (`AllowedClients`, `AllowedScopes`, `AllowedWorkloadConfiguration`) | `shared-identity.yaml` (`GatewayRuntimeMachineClient`, `GatewayRuntimeCredentialProvider`), token catalog `runtime-inbound-access-token`, `gateway-workload-access-token` |
| Agent client secret | Cognito (`GenerateSecret`) | Not a token: `CLIENT_SECRET_BASIC` for the M2M grant | Cognito to the Token Vault (`GetAtt`), nowhere else | Cognito token endpoint | Token catalog `agent-gateway-client-credential` (`storage: token-vault-only`) |

Values from the register: issuer and client IDs from the `aigp-np-identity`
outputs in SSM (`np.toml` `[identity_from_ssm]`, `ApprovedClientIds`);
`RequiredOAuthScope` and `ConsoleScope` = `aigp-np/console`; `GatewayScope` =
`aigp-np/invoke`; resource server `aigp-np` (`apps/console/infra/config/np.toml`).

### Steps

| Step | What happens and what is checked | Source |
| --- | --- | --- |
| 1 | The Builder signs in. The pool mints the access token. | `apps/console/infra/templates/shared-identity.yaml` (`BrowserClient`) |
| 2 | CHECK 1. The HTTP API JWT authorizer checks issuer = pool issuer, audience = the Console client, and the route scope `RequiredOAuthScope`. | `apps/console/infra/templates/console.yaml` (`ConsoleJwtAuthorizer`, `AuthorizationScopes`) |
| 3 | CHECK 2. The Console API reads only the verified claims from the request context. It requires `token_use` `access`. With a shared issuer it requires the exact issuer, a trusted client and the required scope. It maps `cognito:groups` to personas. `POST /v1/build/try-agent` requires `build:test` in the application scope. | `apps/console/api/src/aigp_console_api/auth.py` (`resolve_principal`), `try_agent_routes.py` |
| 4 | The Console API sends the same `Authorization` header to `{Gateway}/{stage}-runtime/invocations` with a new policy session ID. One attempt, 60 s. | `try_agent_routes.py` |
| 5 | CHECK 3. The Gateway authorizer is `CUSTOM_JWT`: discovery URL = pool issuer; `AllowedClients` = `ApprovedClientIds` (the Console client and `AgentMachineClient`); `AllowedScopes` = `GatewayScope` and `ConsoleScope`; custom claim `token_use` EQUALS `access`. | `apps/console/infra/templates/shared-services.yaml` (`Gateway`) |
| 5 | CHECK 4. The REQUEST interceptor verifies the token again: RS256 with a `kid` from the pool JWKS, issuer, `exp` and `iat` (at most 24 h apart), `token_use`, `client_id`, at most 16 unique scopes. It does not check `aud` (Cognito access tokens have none). `_identify` requires that the `client_id` is an approved identity and that its scopes are exactly the approved set. | `apps/console/api/src/aigp_console_api/providers/aws/shared_gateway.py` (`CognitoMachineVerifier`, `_identify`) |
| 6 | The Runtime target uses `OAUTH` `CLIENT_CREDENTIALS`: the Gateway calls `GetWorkloadAccessToken` for itself, then `GetResourceOauth2Token` on `GatewayRuntimeCredentialProvider` for `aigp-np/runtime`. The Builder token stops at the Gateway. `JWT_PASSTHROUGH` gave the Runtime no workload identity chain: 401 "Transaction token required" (np, 2026-11-12). | `onboarding-agent` `kit/runtime-target.yaml`, `shared-gateway-execution-role.yaml` (`RuntimeTarget*`) |
| 6 | CHECK 5. The Runtime authorizer is `CUSTOM_JWT` on the same issuer. `AllowedClients` is `GatewayRuntimeMachineClient` only, `AllowedScopes` is `aigp-np/runtime`. `AllowedWorkloadConfiguration` names this Gateway, so a call that does not pass the Gateway is refused. | `apps/console/infra/templates/use-case-dedicated-services.yaml` (`Runtime`) |
| 7 | CHECK 6. The Runtime gets a workload access token for the workload identity and the inbound caller (`GetWorkloadAccessTokenForJWT`). AgentCore Identity checks that the inbound JWT is signed and not expired. The inbound caller is the Gateway runtime client, not the Builder: user attribution stays at the Gateway and the REQUEST interceptor until a custom-header follow-up carries it to the agent. The agent reads the token from `BedrockAgentCoreContext`. | Token catalog `runtime-workload-access-token`; `onboarding-agent` `src/onboarding_agent/app.py` |
| 8 | CHECK 7. For each Gateway call, `TokenVaultGatewaySigner` calls `GetResourceOauth2Token` with `oauth2Flow` M2M at `AIGP_GATEWAY_CREDENTIAL_PROVIDER` for `AIGP_GATEWAY_SCOPE`. `RuntimeRole` may call it only on that provider. HTTPS only. | `sdk/runtime/src/agentic_harness/shared/identity/integrations/agentcore/token_vault.py`, `use-case-dedicated-services.yaml` (`RuntimeRole` `GatewayToken`) |
| 9 | CHECK 8. The Token Vault gets a `client_credentials` token from Cognito with `CLIENT_SECRET_BASIC`. The client allows only the `invoke` scope. The token is valid for 5 minutes and is not cached. | `shared-identity.yaml` (`AgentMachineClient`, `AgentGatewayCredentialProvider`) |
| 10, 11 | The agent sends the M2M token as Bearer. CHECK 3 and CHECK 4 run again. The interceptor maps the `client_id` to the binding through `agent_client`. The agent identity holds the tool and model routes only, not the Runtime route. | `shared_gateway.py` (`identities`), `apps/console/infra/tools/host.py` (`build_approved_configuration`) |
| 12 | The Gateway calls the targets with its own role (`GATEWAY_IAM_ROLE`). No user or agent token goes to a Lambda or model target. | `onboarding-agent` `kit/search-docs.yaml`, `use-case-dedicated-services.yaml` |

### Failure codes

| Code | HTTP | When | Source |
| --- | --- | --- | --- |
| AWS authorizer error | 401 or 403 | API Gateway, Gateway or Runtime authorizer refuses the token. The Console passes Gateway errors through unchanged. | `console.yaml`, `shared-services.yaml`, `use-case-dedicated-services.yaml`, `try_agent_routes.py` |
| "An access token is required." | 401 | Not an access token, or no Bearer header | `auth.py`, `try_agent_routes.py` |
| "Shared identity binding mismatch." | 401 | Wrong issuer, client or scope on a shared issuer | `auth.py` |
| `identity_claims_invalid` | 401 | The claims do not normalize to a principal | `auth.py` |
| `action_denied` | 403 | No `build:test` in the application scope | `try_agent_routes.py` |
| `ADMISSION_DENIED` (`identity_or_scopes_unapproved`) | 403 | Unknown `client_id`, or scopes not exactly the approved set | `shared_gateway.py` (`_identify`) |
| `ADMISSION_DENIED` (`admission_unavailable`) | 403 | Interceptor verification fails (signature, issuer, claims, session header) | `shared_gateway.py` (`request`) |
| Signer `AuthenticationError` or `KeyError` | none | No workload token, non-HTTPS URL, no usable token, or a missing env name; the agent makes no Gateway call | `token_vault.py` |

## Pending changes (open PRs)

Both are on HOLD until X-8. The page describes `main` without them.

| PR | Finding | Change |
| --- | --- | --- |
| #290 | TOK-8 | `CognitoMachineVerifier` takes `allowed_clients` and refuses any other `client_id` inside verification. Empty fails closed at construction. |
| #291 | TOK-7 | The interceptor admits a Console user token only if one of its groups is approved for its client (`user_groups: [console-builder]` in the np approved configuration). Today any Console persona token with `aigp-np/console` passes the Gateway; only the Console route checks `build:test`. Stacked on #290. |

## Where preflight covers it

The `agentcore-wiring` stage of `apps/console/infra/tools/wiring_preflight.py`
is read-only and in report mode
(`apps/console/infra/iam-catalog/preflight-modes.yaml`: `agentcore_wiring: {mode: report}`).
The token catalog test pins every authorizer block to its template.

| Diagram check | Preflight hop | CI test |
| --- | --- | --- |
| 1 to 3 | (none live for the Console API) | `tests/unit/test_token_catalog.py` (the `authorizers` blocks of each entry pin the template) |
| 3 | `gateway-inbound`: `CUSTOM_JWT` on the pool issuer, `allowedClients` = the identity stack's two clients, scopes on the pool resource server, persona groups exist | `test_wiring_preflight.py::test_gateway_clients_not_the_identity_stacks_fail`, `test_token_catalog.py` |
| 4 | (code only) | `apps/console/api/tests/test_shared_gateway.py` |
| 5 | `runtime-inbound`: each stage Runtime `READY`, same issuer, `allowedClients` = the Gateway runtime client, `allowedScopes` = its scope | `test_wiring_preflight.py::test_a_runtime_admitting_another_client_fails` |
| 6 to 9 | `runtime-outbound`: Token Vault provider `READY`, its secret readable by the Runtime role, the workload identity exists, the M2M client has `client_credentials` and the Gateway scope | `test_wiring_preflight.py::test_a_runtime_role_that_cannot_read_the_token_secret_fails` |

## Open points found while writing this page

- No preflight hop checks `AllowedWorkloadConfiguration` on the Runtime
  (`runtime-inbound` checks the issuer and `allowedClients` only, per the
  `wiring_preflight.py` docstring). The token catalog test pins it in the
  template, but a live drift would not show.
