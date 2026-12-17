# Best practices

## Certification

- Use bounded synthetic identities and injected verifiers for deterministic
  local probes; never put real tokens, claims, or principals in evidence.
- Let Identity's contract probe own its `identity -> contracts` and
  `identity -> config` edges.
- Keep live IdP, AgentCore, policy, and credential checks as explicit
  higher-stage probes with separate budgets and applicability.
- Never import `agentic_harness_testing` from Identity runtime modules.

## Module ownership

- Import domain behavior from its canonical owner: `authentication`, `actors`,
  `delegation`, `authorization`, `credentials`, or `audit`.
- Put AWS and AgentCore mechanics under `integrations`; provider-neutral modules
  define models and ports and never create provider clients eagerly.
- Use `agentic_harness.shared.identity.config` for authentication configuration. Applications
  compose the owner-local base models instead of creating new generic auth
  models in a central configuration package.
- Keep package-root and historical module imports for consumer compatibility,
  but do not add new implementation logic to compatibility facades.
- Treat `integrations/agentcore` as the native managed identity path and
  `integrations/gateway` as an optional extension, never a mandatory second
  identity system.

## Authentication and normalization

- Select one issuer family per endpoint/profile. Cognito, Entra ID, generic
  OIDC, IAM, and API-key transition modes are not fallback chains.
- Verify signature, issuer, audience, expiry, not-before/time, algorithms,
  relying-party client, token use, and required scopes before normalization.
- Normalize only immutable subject, provider tenant, roles/scopes, auth
  method/context, time bounds, and hashed event/session/token references.
- Prefer Entra `oid` over mutable UPN/email and use application roles rather
  than copying large group memberships into application tokens.
- Treat Cognito access-token `client_id` plus scopes as the relying-party
  binding when that token profile intentionally omits `aud`.
- Keep Cognito optional. Prefer a public authorization-code client with PKCE,
  admin-only user creation, refresh-token rotation, token revocation, short
  access-token lifetime, and user-existence suppression. Never put an
  app-client or external-IdP secret in source configuration.
- Treat Cognito federation as token normalization, not authorization. Map the
  federated provider tenant to the application security domain server-side and
  keep AVP, `RunAuthority`, actor binding, and target checks unchanged.
- Map provider tenants to application security domains server-side. Never trust
  a tenant header, tool argument, model output, or raw provider tenant as
  resource ownership.
- Humans use authorization code + PKCE and step-up/MFA for consequential review.
  Services use a distinct client or IAM role; never one shared API key.
- AgentCore Runtime/Gateway use exactly one inbound authorizer per boundary.
  Deploy separate IAM and JWT boundaries when both are required.
- For a private endpoint with no external IdP, authenticate only an
  infrastructure-attested `WorkloadIdentity`, require an exact workload/role/
  Runtime allowlist, and map it to a deployment-owned security domain. Empty or
  unresolved evidence denies.
- Never derive workload identity from a caller header, tool argument, model
  output, or unsigned metadata. The host resolver is part of the trust boundary.
- Do not use workload-only mode when the operation needs human attribution,
  consent, step-up authentication, HITL reviewer identity, or OBO. Select OIDC
  or federation for those endpoints.

## Actor identity and authorization

- Reuse `TargetIdentityRequirements` wherever another capability describes target
  authentication, workload, actor-binding, audience, principal, or delegation
  requirements. Do not maintain parallel consumer schemas.
- Attest the current logical agent and authenticated workload independently,
  then require an exact `ActorBinding`.
- Bind production actors to the narrowest available combination of agent,
  workload/AgentCore ARN, IAM role, Runtime ARN, account, Region, environment,
  release, image digest, and capability set.
- Do not trust `AGENT_NAME`, an environment Runtime ARN, or image metadata by
  itself; compare deployment/runtime evidence to the expected catalog.
- Use AVP for application resource decisions, `RunAuthority` for durable
  delegation, AgentCore Policy for supported Gateway policy, IAM/resource
  policies for AWS access, and target checks for the final resource. These are
  independent layers.
- Treat principal-derived context as immutable. Request attributes may describe
  the operation but cannot replace identity, tenant, ownership, scope, or role.
- Require the exact propagated authority version. Missing or stale versions
  deny; they never authorize against the latest record implicitly.
- New authorities use exact Agent+Workload bindings. Compatibility bindings are
  migration evidence, not a production issuance format. Reject them in
  `ENFORCE`; use `LOG_ONLY` only as a time-bounded migration mode while rotating
  stored authorities to exact bindings.
- Use `ActorScopedGrant` whenever an authority binds more than one worker or
  logical agent. Give each exact actor explicit `ActorPermissionScope`
  action/resource pairs; never combine scoped grants with authority-wide legacy
  scope or independent action/resource lists.
- Add negative tests proving every actor is denied the other actors' unique
  operations. A positive test for each intended operation is not sufficient.
- Re-authorize cache hits, retries, failover, durable resume, memory access, and
  response release.

## Delegation

- Issue authority server-side after resource ownership and application action
  authorization. IDs alone grant nothing.
- Treat propagated job, application, tenant, authority ID, and authority version
  as lookup and correlation hints only. Never reconstruct a principal directly
  from a queue message, workflow history, header, model output, or tool payload.
- Restore delegated ownership with `AuthorityIdentityResolver`: authenticate
  the receiving workload, load the exact authority version from the trusted
  store, validate every propagated binding, then project the principal through
  `AuthorityPrincipalFactory`.
- Configure required restoration to fail closed on missing, stale, revoked, or
  mismatched authority. Optional restoration is only for explicitly
  non-authoritative compatibility paths.
- Make child authority a strict subset of parent actors, targets, actions,
  resources, purpose, audience, expiry, and delegation depth.
- Use immutable successor versions for pause, completion, revocation, expiry,
  HITL release, and scope changes.
- Keep only opaque job/authority/version references in queues, Temporal history,
  AgentCore requests, and model/tool context.
- Use bounded nonces/idempotency records for high-risk or non-idempotent actions.
- When the application requires atomic business creation and initial authority,
  write business state, authority reference, authority record, and audit outbox
  in one conditional transaction owned by the application composition.
- Run scheduled, evaluation, maintenance, and other no-user tasks inside
  `SystemWorkloadAuthorityScope`. Supply an exact `SystemAuthorityPolicy`, keep
  its TTL short, persist it when enforcement requires durable lookup, and revoke
  it on scope exit.
- Require the bound context to contain the exact logical agent and authenticated
  workload. Issue system authority through `ActorScopedGrant` and explicit
  `ActorPermissionScope` pairs; never write new system authorities through the
  legacy independent scope lists.
- Use one shared action, one shared resource, or equal-length action/resource
  collections paired by position. Reject ambiguous many-to-many inputs instead
  of inferring a Cartesian permission set.
- Exercise system workloads with `RunAuthorityAuthorizer` in `ENFORCE` and test
  agent, workload, action, and resource mismatches independently.
- Never use system authority to fabricate end-user attribution, consent,
  reviewer identity, or OBO semantics. It represents an authenticated service
  workload with deliberately bounded delegated authority.

## Gateway and target enforcement

- Resolve the Gateway identity from deployment metadata and verify exact
  Gateway ARN, account, and Region. Do not accept self-asserted Gateway context.
- Resolve exact MCP/HTTP operation, target, action, and resource before
  authorization; use one canonical action mapper on client and interceptor legs.
- Use native AgentCore Identity and Policy as the managed Gateway baseline.
- Add request/response interceptors only for a reviewed external PDP,
  transformation, or buffered release requirement; do not duplicate native
  controls by default.
- Run an enabled extension PEP and target PEP independently. Gateway
  reachability is never sufficient because the Gateway invokes targets using
  its own execution role.
- Repeat response authorization in an enabled buffered response interceptor;
  streaming targets enforce release inside the target.
- Allowlist propagated headers and context. Never forward raw identity claims,
  authority documents, caller credentials, or managed WAT.
- Keep direct model/tool/data fallback disabled when it would bypass Gateway or
  target controls.
- Keep AgentCore Cedar in `LOG_ONLY` through local Cedar tests and a measured
  cloud shadow period. Promote separately only after parity and explicit
  approval; do not confuse shadow policy with application authorization.

## OBO, federation, and M2M

- Use IAM/workload credentials for AWS-owned resources, M2M for system-owned
  integrations, `USER_FEDERATION` for interactive consent, and OBO for
  user-specific downstream access.
- OBO requires a live valid subject token and provider support. It is not
  durable consent and does not replace `RunAuthority`.
- Exchange per audience. For Agent A -> Agent B -> service, Agent B performs a
  new exchange for the service; no token is forwarded to another audience.
- Bind resource tokens to the minimum scopes and explicit audience/resource
  indicators. Restrict credential providers to allowed workloads.
- Treat an authorization URL/session URI as pending interaction, not successful
  token issuance. Bind callbacks to the same active application user and
  validate state/CSRF.
- AgentCore WAT is opaque and service-managed. Do not decode, set, log, store, or
  forward it.
- In managed Runtime/Harness JWT mode, adopt the propagated WAT rather than
  calling `GetWorkloadAccessTokenForJWT` again, but explicitly classify whether
  it is user-bound. In self-hosted mode, perform the JWT-to-WAT exchange
  explicitly and grant it only to that workload.
- Prefer `exchange_user_on_behalf_of` for user OBO so workload-only tokens,
  ambiguous audiences, duplicate scopes, and raw subject-token overrides fail
  before the AgentCore call.
- Scope `GetResourceOauth2Token` to the exact directory, workload identity,
  Token Vault, and OAuth provider resources. Deny user-id token issuance by
  omission unless separately approved.
- For IAM outbound web identity, verify account readiness, allowlist audiences,
  keep lifetime short, validate the external relying party, and grant
  `sts:TagGetWebIdentityToken` only when token tags are required.
- Keep short-lived credentials in trusted adapters outside model context; use
  Token Vault or Secrets Manager with customer-managed KMS keys where relevant.

## HITL

- Require fresh reviewer identity, authentication context, assignment,
  separation of duties, expected resource/review versions, idempotency, and a
  narrow release authority.
- Write decision, review transition, application transition, and audit outbox in
  one conditional transaction. Exactly one concurrent reviewer wins.
- Hold notifications, LOS updates, and other irreversible side effects until
  required review and quality gates succeed.
- AgentCore temporal policy may prove sequencing, but distinct-human approval
  remains an application/AVP/durable-state decision.

## Observability and audit

- Propagate one `IdentityContext` and W3C trace context through API, durable
  execution, Runtime, Gateway, tools, memory, cache, and HITL.
- Project Identity-owned facts through `IdentityEvidenceProvider`; do not
  reconstruct identity evidence independently in each telemetry adapter.
- Inject a keyed, purpose-separated `ReferenceFactory` from the application
  composition layer. Rotate keys and purpose versions deliberately, and retain
  the version metadata required to query an approved correlation window.
- Without a reference factory, emit bounded classifications only. Never use a
  raw ID, ARN, deterministic unkeyed hash, token claim, or provider subject as a
  fallback correlation value.
- Join provider auth event, pseudonymous principal, security domain,
  application/job/authority, agent/workload/runtime, target, decision, policy,
  contract/release, and trace/span through opaque `SafeReference` values.
- Keep principal, tenant, application, job, authority, workload, and target IDs
  out of metric dimensions. Use bounded action/outcome/reason/provider/agent/
  environment/risk classes.
- Write the Identity-owned durable `AuditEvent` before optional operational
  telemetry. Required audit remains fail-closed; generic `TelemetrySink`
  publication is best effort and must not become an authorization dependency.
- A generic evidence `AuditSink` may retain cross-capability envelopes, but it
  cannot substitute for the Identity domain audit/outbox.
- Project response-release decisions with the dedicated helper after the
  release policy has been evaluated and durably audited.
- Separate sampled operational telemetry, unsampled authorization domain audit,
  optional generic evidence audit, and CloudTrail evidence. Alarm on missing
  context, audit loss, actor mismatch, token/provider failures, direct
  invocation, decision flips, telemetry gaps, and trace gaps.
- Never record JWTs, WATs, downstream tokens, secrets, authorization URLs,
  UPN/email/name, full groups, raw device identifiers, provider event payloads,
  prompts, or applicant PII.

## Deployment and testing

- Give each Runtime/tool/worker a distinct least-privilege role and AgentCore
  workload identity; scope trust with `SourceAccount`, narrow `SourceArn`, and
  `iam:PassedToService` conditions where supported.
- Grant AVP-enforcing hosts `verifiedpermissions:IsAuthorized` only on the
  configured policy-store ARN plus exact authority/audit resources.
- Validate CloudFormation, change sets, IAM policy simulation, policy schemas,
  and local Cedar fixtures before live probes.
- Test wrong issuer/audience/client/scope/provider tenant, unmapped domain,
  wrong tenant/owner, wrong actor tuple, stale/revoked authority, OBO audience
  misuse, downgrade attempts, replay, direct target access, and audit failure.
- Run local provider fixtures and local Gateway/interceptor tests first, then
  live Cognito/Entra, AgentCore Identity, OBO/M2M, cross-tenant, revocation, and
  full application journeys.
- Retain/PITR-protect authority and audit state, encrypt with customer-managed
  KMS keys, and verify teardown does not strand encrypted data behind deleted or
  disabled keys.

## Production agent operating patterns

- Bind each agent handoff to the exact target, contract, task purpose, and
  authority version. A typed envelope improves validation but grants nothing.
- Authorize a complete parallel wave before any member starts, then recheck the
  exact target at every invocation boundary.
- Give a delegated child only its task-scoped tools and credentials, never the
  parent's complete catalog or credential set.
- Audit context handoffs using contract/source/target references, structural
  allowed/omitted/redacted counts, decision, and outcome—never transferred
  content.
- Preserve one objective correlation reference and distinct invocation
  references so parallel children remain joinable without becoming the same
  actor or authorization decision.
