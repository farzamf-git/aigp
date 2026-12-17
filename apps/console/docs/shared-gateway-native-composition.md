# Shared Gateway application admission and accounting

The shared Gateway is a platform service. Applications register their own
machine identity, allowed tool routes, enforced budgets and isolated state
tables through an approved platform configuration. Application requests cannot
select a table, price, factory, credential, policy or allocation identity.

This AWS host composes the existing public SDK `GatewayFinOpsInterceptor`,
`FinOpsController`, `DynamoDBBudgetLedger` and
`DynamoDBGatewayCorrelationStore`. It adds native identity and deployment
authority around those owners; it does not introduce another financial ledger.

> **Target design (plan CTL-7):** budgets hold at five levels (account, line of
> business, use case, agent, session) instead of today's application budget
> scopes. See [platform planes](../../../docs/platform-planes.html) and [the plan](../../../docs/ROADMAP.md).

## Approved configuration

`AwsPlatformConfiguration.shared_gateway` is optional and absent from old
registration receipts when it is `None`. Any nonempty configuration participates
in the registration configuration digest and therefore invalidates stale
reviewed receipts. Runtime configuration is the existing private,
content-addressed, version-pinned approved onboarding S3 object.

The closed `SharedGatewayConfiguration` declares:

- AWS account and Region, exact Gateway ARN, regional Cognito issuer and shared
  routing table ARN.
- Exact Cognito client IDs, exact OAuth scopes, application/environment/scope,
  agent, owner, resource and release references.
- Trusted SDK allocation and enforced USD budget policies, with both application
  and agent scope limits. The maximum sum of every request's components must fit
  the single-request ceiling.
- Separate application ledger, correlation and projection tables. Tables cannot
  overlap another client or the shared route lookup.
- A fixed priced Gateway invocation component and approved tool routes. Each
  tool declares its exact target ID, closed arguments and positively priced,
  bounded monetary components.
- Tool usage receipts with a closed local JSON-schema dialect, exact JSON
  pointers, integer quantity bounds, pinned unit prices and an exact decimal
  amount. The host recalculates the amount; returned business totals are not
  invocation costs.
- Optional `metadata_schema_by_argument`: closed metadata arguments that are
  validated and removed before target dispatch. Their values never supply
  identity, policy, price or cost authority.

The schema dialect accepts bounded closed objects, bounded arrays, bounded
integers, bounded strings, booleans, constants and enums. It intentionally
does not evaluate external `$ref`, arbitrary code, custom validators or regular
expressions. Required object fields must match the declared properties. A
consumer with a richer schema supplies a reviewed equivalent boundary schema
for this host, rather than an import selected by a browser.

## Request flow

1. Require the native Lambda client-context `REQUEST_ID`. Caller request IDs and
   Lambda invocation IDs cannot replace it.
2. Verify the original bearer JWT against the pinned Cognito issuer's JWKS,
   using RS256, a bounded cache and timeout. Require the issuer, expiration,
   issuance time, `token_use=access`, `client_id` and exact scopes. Cognito access
   tokens use `client_id`; this host does not invent an audience claim.
3. Resolve the fixed application binding and validate the JSON-RPC envelope,
   method, route and arguments before reserving any money.
4. Claim the native request ID in the platform routing table. An already claimed
   request never causes another paid dispatch.
5. Ask the SDK owner to reserve every approved monetary component against the
   application's atomic budget scopes.
6. Persist the SDK correlation document. Its component descriptors are annotated
   from the actual SDK reservations, then the global route becomes admitted.
7. Return the request to Gateway. A write failure or uncertain admission fails
   closed and retains conservative holds for SDK reconciliation.

Only `initialize`, `notifications/initialized`, `ping`, `tools/list` and approved
`tools/call` requests are admitted. Metadata operations require authentication
and a priced Gateway component too. `tools/list` is filtered to the client's
approved tools and does not return an unreviewed pagination cursor.

The global routing table is a native request-context lookup. It is not a ledger
and is not readable by ordinary application callers.

New native routes and client RPC aliases use the SDK's
`storage_retention_version: 1` contract with no physical TTL. Their exact keys
remain claimed after the original request deadline and after settlement.
Legacy rows retain their existing read checks and are not rewritten by a
duplicate claim. Retained lookup evidence permits recovery reads; the SDK's
original logical deadline still prevents expired admission or settlement
retries. See [persistent accounting storage](../../../blueprints/docs/accounting-retention.md).

## Response and recovery flow

The RESPONSE handler does not receive the original request token. It resolves
the exact admitted application from the global native request ID and its
original SDK correlation. It performs SDK settlement before output filtering
or dashboard projection.

A successful tool response must be JSON-RPC 2.0 with the exact admitted request
identifier and one result object. The usage receipt comes from
`structuredContent`, or exactly one JSON text content block. If both exist they
must agree. Error envelopes, conflicting representations, missing receipts,
nonfinite amounts, excessive page counts or incorrect prices cannot prove
ordinary metered usage. The SDK conservatively commits the bounded reserve for
uncertain paid dispatch; the host does not infer that an error proves no work
occurred. Invalid results return a sanitized denial after cleanup.

Each monetary component gets a separate SDK immutable outbox `UsageEvent`:

```text
event_id = "usage:" + SHA256(native_REQUEST_ID + "\0" + component_ref)
```

Correlation `metadata.components` contains `component_ref`, `event_id`, `kind`,
`price_version`, `maximum_amount_usd` and the actual SDK `reservation_id`.
Read-back must check the one-to-one component/reservation/outbox association.
The SDK's top-level `settlement_ref` is the first component event; it is not an
aggregate event or proof of the total on its own.

The first response settlement timestamp is stored in the global route so a
lost commit response reuses identical event bytes. Response retries cannot
charge twice. Projection failures cannot reopen settled money or cause another
paid request. The reconciliation schedule uses the SDK's existing expiry,
orphan hold and durable lease implementation; it does not release uncertain
reserves merely because a response or correlation write was lost.

## Observations and billing classes

The response host reads each committed event back from the application's
immutable SDK outbox before producing cost observations. The projection is not
a second source of money. It labels modeled native API usage `priced-usage`,
`provider-live` and the client binding's `application-usage` or
`validation-canary` billing class. `provider_billing_final=false` remains
explicit. These records are not an AWS invoice.

Costs are projected once per component, while request count and trace are
projected once per native request. Failed or uncertain execution does not
produce a successful trace. Projection rows are closed, contain no token,
prompt, response body or personal user identity, and use an exact application
partition. The deployment-owned top-level
`consumer_observation_retention_seconds` controls storage retention independently
of the observation's current-proof `expires_at`. It defaults to thirty days and
is strictly bounded from one to ninety days. New DynamoDB TTL equals
`observed_at + retention`; observation freshness remains unchanged (typically
300 seconds). This setting participates in the complete pinned platform
configuration and is outside the shared monetary composition and feed binding.
Both receiver writers and Console readers consume the same reviewed value.

Readers retain original cost/request/trace facts within that approved horizon,
with their original source, billing/evidence class, release and timestamps.
Expired cost/metric/budget/health observations remain stale; retained history
cannot prove current health, available budget, or application acceptance.
Historical measured spans remain inspectable, while expired health summaries
are excluded from current telemetry logs. Legacy rows whose TTL equals
`expires_at` are readable but may already be deletion-eligible; this change
cannot recover deleted history or extend a legacy row by retrying it. Approved
external rows without a TTL also obey the bounded read horizon.

Because native TTL deletion is asynchronous, the reader excludes rows past the
approved retention boundary even if DynamoDB still returns them. It validates
every row's scope, provenance and content-free schema before exclusion, and
never changes `expires_at` to manufacture freshness. Readers query bounded pages
and report truncation; a truncated feed is not complete retained history.

The shared host is the owner of projections for its outbox events. Consumer
adapters may publish distinct client or business observations; they must not
overwrite the same immutable ledger event with different row content.

## Infrastructure and host integration

`infra/templates/shared-interceptors.yaml` creates REQUEST, RESPONSE and
reconciliation functions from exact S3 code-object versions and SHA-256-pinned
Lambda versions, retained encrypted logs, bounded concurrency and an exact
scheduled reconciliation payload. There are no function URLs or browser routes.

Before planning the stack, the host calls the pure
`infra/tools/shared_gateway_permissions.py:synthesize` function. Its required
inputs are the closed shared Gateway configuration, exact account/Region,
versioned configuration object reference, encryption key ARN, execution-role
ARN, current native Gateway-role trust document and independently verified
table ownership receipts. It returns a detached template with exact native
policies for three roles. Missing, foreign, stale or ambiguous ownership cannot
grant table permissions. Reviewed receipts bind the resulting template and
native configuration together.

REQUEST can reserve and write request context; RESPONSE can settle, read the
outbox and write exact projection partitions; reconciliation can query only
the SDK's approved pending-expiry and runtime-timeout index partitions.
The synthesis grants no Scan, Secrets Manager read, KMS signing, Cost Explorer
business calls or arbitrary resources. Configuration reads include the exact
S3 object version. Projection conditions include exact leading keys and a
non-null condition.

AgentCore's documented interceptor invocation uses the Gateway service role.
Qualified Lambda permissions therefore name that exact role ARN. The
independently reviewed Gateway role trust must bind the Bedrock AgentCore
service principal, exact Gateway `aws:SourceArn` and exact `aws:SourceAccount`.
Source conditions on an assumed-role Lambda permission must not be confused
with service-principal permissions. The EventBridge reconciliation permission
does use its exact schedule SourceArn and SourceAccount.

The Gateway is created separately to avoid a role/Gateway dependency cycle.
Native bootstrap must expose no targets or Cedar permits until the real Gateway
ARN has been read back, role trust is pinned exactly, the approved configuration
is published, and qualified interceptor versions are installed.

Entry points:

```text
aigp_console_api.providers.aws.shared_gateway.request_handler
aigp_console_api.providers.aws.shared_gateway.response_handler
aigp_console_api.providers.aws.shared_gateway.reconciliation_handler
```

The functions reuse `AIGP_CONSOLE_MANIFEST_BUCKET` and the existing
`AIGP_CONSOLE_ONBOARDING_CONFIGURATION_{BUCKET,KEY,VERSION,SHA256}` environment
fields. The deployment bundle must include the reviewed SDK AWS and identity
dependencies, including boto3 and `pyjwt[crypto]`. No server-side client secret
is needed for JWT verification.

## Verification boundary

Local gates exercise genuine SDK reserves, component settlement, immutable
outbox projection, two isolated application scopes, wrong-client routes,
payload spoofing, JWT signature and claim failures, request replay, mismatched
response IDs, overbound receipts, uncertain writes and recovery. Infrastructure
gates check template schema and focused cfn-guard rules.

Provider-live acceptance still requires: native account/Region read-back;
encrypted table schemas and GSIs; exact role trust and qualified invocation;
JWT acquisition for two isolated clients; ordinary tool calls and immutable
request/reservation/event read-back; cross-client denial; bounded cost and
receipt checks; and Console observation correlation. Local tests and template
validation alone do not prove these native checks.

Primary AWS references:

- [Interceptor permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-interceptors-permissions.html)
- [Gateway role and Lambda permissions](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-prerequisites-permissions.html)
- [Qualified Lambda resource permissions](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-lambda-permission.html)
