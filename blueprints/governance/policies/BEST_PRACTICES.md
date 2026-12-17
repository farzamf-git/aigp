# Best practices

## Cedar and AgentCore Gateway

- Keep AgentCore Gateway as the native authorization boundary; do not add a
  second local interceptor that can drift from the generated Gateway schema.
- Authorize exact gateway ARNs and exact MCP/API/runtime actions.
- Render runtime actions as `<target>___POST:/invocations`.
- Use target action groups for native inference connectors.
- Generate a local schema mirror and run allow plus default-deny tests with the
  official Cedar CLI before cloud mutation.
- Treat the local mirror as preflight only. AgentCore
  `FAIL_ON_ANY_FINDINGS` validation remains authoritative.
- Poll create/update operations until the policy reaches `ACTIVE`; fail on
  terminal validation states or timeout.
- Start definitions and the Gateway association in `LOG_ONLY`. Promote only
  after correlated probes cover every discovered operation and action group.
- Repeat probes under `ENFORCE`; automatically restore `LOG_ONLY` on failure.
- Roll back the Gateway association to `LOG_ONLY` before downgrading active
  permit definitions, avoiding a default-deny gap while the association still
  enforces.
- Treat the policy-engine KMS key as immutable and reconcile retained engines
  by summary to avoid decrypting unrelated engines with stale keys.
- Treat generated policies as candidates: inspect generation findings and
  exact operations, select an asset explicitly, validate it, and deploy it in
  `LOG_ONLY`. Never auto-promote natural-language output.
- Cover the supported Gateway action surface: MCP tool calls, Runtime HTTP
  invocations, and inference/proxy action groups. MCP prompts and resources
  remain outside tool-call enforcement.

## Identity and contracts

- Consume identity context; never parse credentials, JWTs, or STS sessions here.
- Select `AgentCore::IamEntity` for `AWS_IAM` and
  `AgentCore::OAuthUser` for `CUSTOM_JWT`.
- Do not reinterpret `AUTHENTICATE_ONLY` as `AgentCore::IamEntity`. It verifies
  SigV4 but exposes no typed caller identity to AgentCore Policy. Use
  `AWS_IAM`/`CUSTOM_JWT` for typed native Cedar, or authorize through a request
  interceptor/downstream boundary.
- Use `$.context.iam.principal` for agent buckets and a trusted source identity
  or validated JWT claim for initiating-user buckets.
- Under `CUSTOM_JWT`, use distinct validated claims for workload/client and
  initiating user (for example `client_id`/`azp` and `sub`/`oid`). Never create
  two differently named limits over the same subject bucket.
- Attach stable Cedar/rate references to target contracts and validate all
  references before registration or deployment.
- Never interpret Registry metadata as an authorization decision.

## TPM/RPM

- Keep target, agent-per-target, and user-per-target ceilings independent.
- Apply TPM only to inference targets. MCP, API, Runtime and tool targets use
  RPM without an invented token dimension.
- Put exact dimensions before wildcard identity dimensions. AgentCore permits
  `"*"` only in trailing key positions.
- Prefer individual create/update APIs for owned IDs so unrelated limits are
  preserved. Use `BatchPutGatewayRateLimits` only when one owner explicitly
  controls the complete Gateway limit set.
- Require proof that STS `SourceIdentity` is enforced or that the selected JWT
  claim is validated before creating a user bucket.
- Derive identity dimensions from the Gateway's deployed authorizer. Never use
  IAM principal/source-identity paths under `CUSTOM_JWT`, because a missing
  dimension causes native rate limiting to fail open.
- Treat a 429 as a policy outcome; never automatically replay side-effecting
  operations.
- Remember that native rate limits are fail-open and are not authorization,
  budgets, or downstream provider quotas.

## Native temporal policy

- Prefer native Dogwood policy for Gateway-mediated MCP tools.
- Reuse one opaque `x-amzn-bedrock-agentcore-policy-session-id` across the
  complete related interaction.
- Start a new session after a temporal policy is created or updated; existing
  sessions are invalidated and return HTTP 409.
- Never auto-replay a side-effecting operation after HTTP 409. Persist the
  provided replacement session ID, then resume through normal idempotency.
- Retry an idempotent read at most once, only after the replacement session is
  durably persisted. Treat only AgentCore `ConflictException` as session
  invalidation; unrelated HTTP 409 responses are ordinary transport failures.
- Keep multi-hop Gateway/Runtime chains in the same account and Region when
  relying on service-managed workload access-token propagation.
- Grant `bedrock-agentcore:GetWorkloadAccessToken` only to the Gateway
  execution role and only for the required identity directory/workload.
- Keep each temporal policy within three temporal operators and a 24-hour
  window; keep no more than 25 temporal policies per policy engine.
- Treat `count() < N` session constraints as cooperative guardrails, not hard
  per-user quotas. Use native rate limits for caller quotas.
- Use `DogwoodSessionBudget` for session-local counts or trusted,
  contract-bound cumulative values. Never accept caller/model-declared cost as
  authoritative.
- Keep action names, windows, limits, and trusted value producers in the
  consuming application. The reusable Policies package owns validation and
  rendering, not business quotas.
- Keep durable monetary reservation and settlement in FinOps; policy sessions
  are not daily/monthly billing ledgers.
- Monitor `AWS/Bedrock-AgentCore` `TemporalLatency` and the native temporal
  policy span attributes.
- Materialize the documented `aws/spans` metric filter before declaring
  Gateway throttle alarms; never alarm on a custom metric with no producer.
- Isolate derived throttle metrics by Gateway ARN, stable limit key, and
  `requests`/`tokens`/`connections`. Never dimension metrics by the resolved
  matched entry because it can contain caller or target identity values.
- Pair the span-derived diagnostic alarm with native
  `AWS/Bedrock-AgentCore/Throttles` coverage for all Gateway 429s.

## Host temporal fallback

- Derive history from durable, authoritative execution records.
- Use a whitelist source-action map; ignore unrelated log events.
- Count a prerequisite as successful only when it completed without error.
- Use timezone-aware timestamps and an injected/current UTC clock.
- Keep application action names and limits outside the reusable package.
- Use this evaluator for internal/local/non-Gateway actions, or as an explicit
  provider-capability fallback when the deployed Gateway action schema rejects
  the equivalent native aggregate.
- Configure exactly one owner (`native` or `host`) for each temporal constraint;
  never stack host enforcement around a deployed equivalent Dogwood policy.
- Preserve the native window and limit semantics in a fallback, and derive
  counts from completed durable records rather than process memory.
- Roll it out in `LOG_ONLY` before `ENFORCE`.

## Evidence and observability

- Emit evidence only after the authoritative decision is final.
- Use opaque `SafeReference` values for journeys, principals, workloads,
  policies, and targets.
- Never put raw user, request, session, or principal IDs in metric dimensions.
- Keep telemetry fail-open while authorization and temporal enforcement remain
  fail-closed.

## Certification

- Keep local probes deterministic and side-effect free.
- Use the official Cedar CLI behind the Policies adapter, not shell snippets in
  the manifest.
- Register an integration edge only where Policies calls or consumes the public
  port; downstream use of policy outputs belongs to the downstream consumer.
