# Agentic Identity

`agentic-identity` is the provider-neutral identity and delegated-authorization
capability of AIGP. It supplies reusable models, verification,
policy, propagation, credential-broker, audit, and AWS adapters without knowing
an adopting application's resources, actions, tenants, workflows, or agents.

## What it does

- Verifies and normalizes principal, agent, workload, and delegated-job identity
  with or without an external IdP.
- Authorizes exact actions/resources and manages durable, revocable run authority
  plus workload, M2M, federation, and OBO credential patterns.
- Propagates bounded identity references as routing hints, then restores caller
  ownership only from the exact trusted `RunAuthority` record through
  `AuthorityIdentityResolver` and an injectable `AuthorityPrincipalFactory`.
- Scopes no-user system work with `SystemWorkloadAuthorityScope`, which issues,
  binds, and revokes a short-lived least-privilege authority for the exact
  workload, agent, actions, and resources.
- Emits authorization audit evidence without exposing tokens or raw claims.
- Exposes canonical `TargetIdentityRequirements` for Registry, Gateway, and
  routing metadata without turning compatibility checks into authorization.
- Exposes owner-local `BaseAuthConfig`, `BaseOidcAuthConfig`, and
  `BaseWorkloadAuthConfig` models for applications to inherit or compose.
- Exposes an opt-in `BaseCognitoAuthConfig` profile without making Cognito a
  required AIGP dependency.
- Supplies Context-source scope and authorization adapters that derive opaque
  tenant, principal, agent, workload, job, and authority references, then map
  access to exact `context:source:<operation>` / `ContextSource` policy
  decisions.

## Certification

[`certification/manifest.json`](certification/manifest.json) registers
deterministic local, architecture/trust-boundary, and shared-contract probes
with the reusable Testing capability. Identity owns the consumer-side proofs for
its Contracts and Config dependencies. The manifest is provider- and
application-neutral; live IdP, AgentCore, Cedar, and credential checks remain
explicit higher certification stages.

> **Adoption posture:** identity is an always-active platform core. Local and
> migration environments may evaluate in `log_only`; production application
> authorization is fail-closed. AgentCore Gateway Cedar remains `LOG_ONLY`
> during its measured migration and is promoted separately only after parity
> certification.

![Provider-neutral identity architecture](identity-architecture.svg)

## The four identity levels

The levels are independent facts joined at each policy enforcement point (PEP).
One identifier never impersonates another.

| Level | Model | Meaning |
|---|---|---|
| Principal | `PrincipalIdentity` | Verified human or service caller, normalized from Cognito, Microsoft Entra ID, generic OIDC, IAM, or a bounded local adapter |
| Agent | `AgentIdentity` | Logical agent and immutable release facts such as version, Runtime ARN, image digest, and capability set |
| Workload | `WorkloadIdentity` | Authenticated compute for the current hop: AgentCore, IAM, Lambda, ECS, EC2, Temporal, operator, or local |
| Delegation/job | `JobIdentity` + `RunAuthority` | Opaque execution reference plus durable, versioned, revocable server-side authority |

`JobIdentity` is not an authenticated actor. A job, application, workflow,
session, trace, or authority ID is a correlation/reference value and never a
credential.

## Native Private Key JWT credential-provider registration

`PrivateKeyJwtConfiguration` is exported from both
`shared.identity.integrations.agentcore` and the existing
`shared.identity.aws.token_vault` compatibility facade. Compose it into
`Oauth2CredentialProviderManager.ensure_custom_provider` with
`client_authentication_method="PRIVATE_KEY_JWT"` and omit `client_secret`:

```python
configuration = PrivateKeyJwtConfiguration(
    kms_key_arn=selected_kms_key_arn,
    signing_algorithm="PS256",
    additional_header_claims={"kid": registered_public_key_id},
    additional_payload_claims={"aud": downstream_token_endpoint},
)
provider_arn = manager.ensure_custom_provider(
    "selected-provider",
    discovery_url=issuer_discovery_url,
    client_id=registered_client_id,
    client_authentication_method="PRIVATE_KEY_JWT",
    private_key_jwt=configuration,
)
```

The configuration requires a full KMS key ARN in the credential provider's
Region and permits RS256, PS256, or ES256. Cross-account keys in that same Region
remain possible with an appropriate key policy. Claims are copied into immutable
maps, bounded to ten entries per section, and cannot override service-owned
header (`alg`, `typ`) or payload (`iss`, `sub`, `jti`, `exp`, `iat`, `nbf`)
claims; a downstream `aud` override is supported. Existing client-secret and
OBO grant configuration remains available.

Pure configuration proves neither permissions nor an OAuth exchange.
`configuration.inspect_kms_key(client, region=...)` performs an exact
`DescribeKey` read and checks an enabled asymmetric `SIGN_VERIFY` key, compatible
key specification, and advertised signing algorithm. Set `provider_invoked=False`
for controlled clients. Its bounded evidence explicitly does not certify key
policy permissions. Deployment must separately verify the native service's
`kms:DescribeKey`/`kms:Sign` access and the authorization server's public-key
registration and supported grant. Native AgentCore signs the assertion; AIGP
does not handle private-key material or introduce another JWT signer.

Provider requirements: [Private Key JWT](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/private-key-jwt.html)
and [native configuration shape](https://docs.aws.amazon.com/bedrock-agentcore-control/latest/APIReference/API_PrivateKeyJwtConfig.html).

## Authentication profiles and security-domain mapping

Consumers select exactly one ingress profile per endpoint. Profiles are never
fallback chains.

```text
External IdP profile                         No-external-IdP profile
Cognito | Entra ID | generic OIDC            trusted AWS/AgentCore resolver
  -> JWT cryptographic/relying-party checks    -> WorkloadIdentity attestation
  -> bounded claim normalization               -> exact workload/role/runtime allowlist
  -> provider-tenant allowlist                 -> configured security_domain_id
  -> server-side security-domain mapping       -> service PrincipalIdentity
                       \                       /
                        privacy-safe AuthenticationEvidence
```

Normalization understands provider conventions such as Entra `oid`, `tid`,
`roles`, and `sid`, and Cognito `sub`, `cognito:groups`, `origin_jti`, and
configured custom tenant claims. It emits only bounded evidence and hashes
token/session/event references. It never retains a raw JWT, name, email, full
group set, or other provider payload.

AIGP deliberately does not equate an external provider tenant with an
application tenant. `StaticSecurityDomainMapper` uses deployment-owned keys of
the form `<provider-kind>:<provider-tenant-id>` to assign the application's
opaque `security_domain_id`. Production consumers replace or populate this
mapping from their own trusted configuration. Resource ownership is resolved
server-side through `ResourceContext`; it is not accepted from model, tool, or
request arguments.

The no-external-IdP `workload` profile is for private, machine-owned endpoints
where the attested workload itself is the caller. It accepts only identifiers
from a trusted `WorkloadIdentity` resolver and an exact deployment allowlist;
an empty allowlist denies. It never trusts workload, role, account, tenant, or
security-domain headers. It does not manufacture human attribution, consent,
HITL reviewer identity, or OBO authority. Use OIDC/federation whenever those
semantics are required.

### Optional Cognito adapter

Target (plan X-11): one Cognito recipe and one pool, the existing AIGP pool that
every demo signs in with (Admin owns it); the per-agent budget key uses the
workload identity. See [platform planes](../../../docs/platform-planes.html),
[implementation plan](../../../docs/ROADMAP.md).

Cognito is an ingress adapter, not the Identity capability authority, and it is
off by default. When selected, consumers use a public authorization-code client
with PKCE, short access tokens, refresh-token rotation, user-existence
suppression, and admin-only user creation. An enterprise OIDC or SAML IdP can
later federate into the pool; Cognito then issues the normalized access token
consumed by the same verifier and application security-domain mapping.
Claims required for authorization but absent from Cognito's native access token
must be added by a tightly scoped Pre Token Generation V2 trigger. User-pool
custom attributes alone appear in the ID token and must not be assumed to
protect an API. The trigger should emit only bounded tenant, role, scope, and
authentication-context claims; tokens and raw provider payloads remain outside
logs and durable state.

Consumers that already have an enterprise issuer can configure that issuer
directly on AgentCore Runtime/Gateway and leave Cognito disabled. The Cognito
profile contains no client secret: external IdP and confidential-client
credentials belong in Secrets Manager or AgentCore Identity, never YAML.

## Exact actor and delegation checks

`ActorBinding` binds the logical agent to the workload and deployment actually
executing it:

```text
agent id/version/capabilities
  + workload id/AgentCore ARN/IAM role
  + Runtime ARN/account/Region/environment
  + release/image/attestation evidence
```

New authorities should contain exact Agent+Workload bindings. The reader can
materialize legacy independent agent/workload lists as explicitly marked
compatibility bindings for migration, but consumers should not issue new
compatibility authorities. `RunAuthorityAuthorizer` rejects every compatibility
binding in `ENFORCE`, because the original agent/workload pairing cannot be
reconstructed safely from independent lists. `LOG_ONLY` is the explicit
migration mode: it keeps legacy records readable and observable while operators
rotate them to exact bindings before promotion.

When one durable authority crosses multiple workers, use `ActorScopedGrant`.
Each grant owns one exact `ActorBinding` and one or more explicit
`ActorPermissionScope` action/resource pairs. Matching always occurs within one
pair, so an action from one scope cannot combine with a resource from another.
Scoped grants cannot be mixed with the legacy authority-wide action/resource
fields, so a publisher, workflow worker, Runtime, and tool caller do not inherit
one another's privileges. Existing authority-wide records remain readable.
Legacy grant lists are accepted only when their pairing is unambiguous.

Every protected operation evaluates:

```text
principal
+ exact ActorBinding
+ current RunAuthority id and pinned version
+ action
+ exact resource/target and security domain
+ policy/contract/release versions
+ bounded invocation risk/freshness evidence
```

`RunAuthority` is immutable, time-bounded, versioned, revocable, and
server-issued. Async messages and AgentCore calls propagate only opaque
job/authority/version references. A specialist or tool receives a strict subset
of its parent authority; user tokens and complete authority records do not enter
prompts, workflow history, or tool payloads.

Propagated references are hints, not principal evidence. A receiving workload
first authenticates itself, then `AuthorityIdentityResolver` loads the latest
immutable successor for the authority ID from the trusted
`RunAuthorityStore`, requires its version to match the propagated version, and
verifies the job, application, status, and validity window before asking the
configured `AuthorityPrincipalFactory` to project a principal. Missing, stale,
revoked, expired, or mismatched required authority fails closed.

For scheduled, evaluation, maintenance, and other no-user work,
`SystemWorkloadAuthorityScope` creates a distinct service principal and job
around an already-attested workload. The application supplies a
`SystemAuthorityPolicy`; the reusable scope binds the exact current
`AgentIdentity` and `WorkloadIdentity` into a non-compatibility
`ActorBinding`, issues an `ActorScopedGrant` with explicit
`ActorPermissionScope` pairs, enforces bounded lifetime, persists the authority
when configured, and revokes it on scope exit. `ENFORCE` therefore uses the
same exact-authority path as delegated user work and never falls back to legacy
Cartesian agent/workload lists. It does not invent a human principal or encode
application resources.

System policy inputs remain reusable action and resource patterns. One shared
action may cover several resources, one shared resource may cover several
actions, and equal-length collections pair by position. Ambiguous many-to-many
collections fail closed so a host cannot accidentally widen system authority.

## Gateway, targets, and credentials

Gateway reachability is not authorization. The reusable default uses native
AgentCore IAM/JWT, Identity, Policy, credential providers, and rate controls:

1. The ingress or Gateway authenticates the transport.
2. AgentCore resolves its managed workload/credential identity and exact
   Gateway target/action context.
3. When the application selects a domain preflight, `IdentityService` evaluates
   exact actor, resource, tenant, and authority policy before invocation.
4. AgentCore Policy/Cedar evaluates supported Gateway policy. Cedar remains
   `LOG_ONLY` during migration.
5. The target repeats authorization using its own authenticated workload and
   exact resource context.
6. A custom request/response interceptor may extend the managed path for an
   external PDP, reviewed transformation, or buffered response release.
   Streaming targets enforce response release inside the target.

Custom interceptors are optional extensions. They are not required merely to
connect AgentCore Identity and Policy, and they must not become an accidental
second identity system.

AgentCore Identity and Token Vault are the credential plane:

- workload/IAM credentials for AWS-owned resources;
- M2M OAuth for system-owned external integrations;
- `USER_FEDERATION` for interactive user consent;
- OBO token exchange for user-specific downstream access.

Managed AgentCore Runtime/Harness JWT ingress supplies a propagated workload
access token to trusted application code; `managed_runtime_token(...)` adopts
that token without calling `GetWorkloadAccessTokenForJWT` again and requires
the host to classify it explicitly as user-bound or workload-only. A self-hosted
runtime uses `self_hosted_jwt_token(...)` to perform that exchange explicitly.
Both paths call `GetResourceOauth2Token` only through the exact directory,
workload, Token Vault, and OAuth-provider permissions supplied by IAM.

Use `exchange_user_on_behalf_of(...)` for user OBO. It accepts only a JWT-bound
`WorkloadAccessToken`, one exact audience, and a minimal unique scope set. The
lower-level exchange remains available for non-OBO AgentCore flows.

`OutboundWebIdentityFederation` supports the GA IAM/STS outbound-federation
path for external services that trust the account issuer. It verifies account
readiness, enforces an audience allowlist and current SDK limits, and then calls
`GetWebIdentityToken`. It does not enable the account feature or configure the
external relying party.

OBO does not replace `RunAuthority`. In agent-to-agent flows, each audience gets
its own exchange; a token issued for Agent B is never forwarded to another
audience. The service-managed AgentCore workload access token (WAT) is opaque:
application code must not read, set, log, or forward it.

For AgentCore Harness specifically, JWT ingress can carry per-user identity
into downstream Identity credential flows. Current SigV4 Harness ingress does
not propagate per-user identity to downstream tools; application
`SourceIdentity` remains valuable for IAM/CloudTrail attribution but does not
change that managed-service limitation.

## Observability and audit

`IdentityEvidenceProvider` is the package-owned evidence boundary. It projects
the same `IdentityContext` used for authorization into the generic
`agentic-contracts` `EvidenceEnvelope`:

```text
raw Identity-owned value
  -> injected ReferenceFactory
  -> purpose-separated SafeReference
  -> generic TelemetrySink and/or generic AuditSink
```

The factory is supplied by the consumer's composition layer and owns key
material, environment, security-domain, algorithm, key-version, and
purpose-version metadata. Without a factory, the provider emits only bounded
classifications such as principal type, provider kind, workload kind, action,
outcome, and authority version; it never falls back to a raw ID.

`IdentityService` may receive a generic `TelemetrySink`. Operational evidence is
published only after the Identity-owned domain `AuditEvent` write. Telemetry is
best effort and may be sampled; a telemetry failure cannot replace, suppress,
or weaken the durable audit. In enforced mode, required domain-audit failure
remains fail-closed before telemetry publication.

`IdentityEvidenceProvider.response_release` projects an already-enforced
response-release decision so Gateway and target adapters can join release,
decision, resource, audit, and actor references without importing an
observability package.

Applications compose `IdentityEvidenceProvider` directly. The retired
`identity_log_fields` and `identity_span_attributes` wrappers are not part of
the `0.2` API.

High-cardinality opaque references belong in protected audit/log/span fields,
never CloudWatch metric dimensions. Raw tokens, authorization headers, WATs,
downstream tokens, PII, full identity-provider events, and raw identity IDs are
prohibited.

## Reusable adoption

AIGP owns:

- provider-neutral identity, evidence, actor, resource, invocation, authority,
  decision, and audit models;
- privacy-safe `EvidenceEnvelope` projection over generic `ReferenceFactory`,
  `TelemetrySink`, and `AuditSink` contracts;
- OIDC verification and Cognito/Entra/generic claim normalization;
- optional managed or consumer-managed Cognito relying-party configuration;
- trusted delegated-identity restoration through `AuthorityIdentityResolver`
  and application-injectable `AuthorityPrincipalFactory`;
- scoped no-user execution through `SystemWorkloadAuthorityScope` and
  application-supplied `SystemAuthorityPolicy`;
- exact attested-workload authentication for private deployments without an
  external IdP;
- security-domain mapping and resource-resolution ports;
- AgentCore/IAM workload and Token Vault adapters;
- AVP, RunAuthority, optional Gateway-interceptor, propagation, audit, metric,
  and local test adapters.

An application owns:

- its exclusive ingress choice: OIDC issuer profile, attested private workload,
  or a transitional local profile;
- accepted clients/audiences/scopes or exact allowed workload identifiers;
- provider-domain to application security-domain mappings;
- resource ownership, application actions, actor catalog, and authority scope;
- target authentication choice, audience, scopes, and consent rules;
- composition in its own wiring layer.

Consumer follows this pattern in `src/example_application/app/identity_wiring.py`: it maps verified
provider domains to consumer tenants, supplies consumer actions/resources and
exact Runtime actor bindings, issues tenant-scoped authorities, and chooses
workload/M2M/OBO for its connectors. No consumer type, phase, agent name, table
key, or policy action is a default or dependency of this package.

Consumer deliberately selects OIDC in production because submissions and HITL
decisions have human identity semantics. A non-consumer private service can
inherit `BaseAuthConfig`, select `mode: workload`, and provide an attested
workload allowlist without configuring Cognito, Entra ID, or another issuer.

## Ownership-based package layout

Physical source lives under
`sdk/runtime/src/agentic_harness/shared/identity/`; imports are
`agentic_harness.shared.identity.*`.

```text
agentic_harness.shared.identity/
├── authentication/      # principal models, OIDC, claim mapping, ingress auth
├── actors/              # logical agent, workload, exact actor binding
├── delegation/          # JobIdentity, RunAuthority, safe propagation
├── authorization/       # resource models, authorizers, IdentityService, HITL checks
├── credentials/         # trusted-adapter credential result values
├── audit/               # domain audit, evidence projection, safe telemetry helpers
├── integrations/
│   ├── agentcore/       # native AgentCore context, workload identity and Token Vault
│   ├── aws/             # AVP, DynamoDB, Firehose, SigV4 and workload adapters
│   └── gateway/         # optional interceptor extension and Lambda entry point
├── config.py            # canonical owner-local Identity configuration
├── context.py           # IdentityContext and async-safe execution scope
└── errors.py
```

Native AgentCore Identity is the primary AgentCore integration. The Gateway
interceptor package is optional and is not imported or initialized by the
provider-neutral core.

Canonical imports include:

- `agentic_harness.shared.identity.integrations.aws.verified_permissions`;
- `agentic_harness.shared.identity.integrations.aws.dynamodb`;
- `agentic_harness.shared.identity.integrations.aws.audit`;
- `agentic_harness.shared.identity.integrations.agentcore.token_vault`;
- `agentic_harness.shared.identity.integrations.agentcore`;
- `agentic_harness.shared.identity.integrations.gateway`;
- `agentic_harness.shared.identity.integrations.temporal` — opaque authority/job propagation.

Package-root imports and historical paths such as `agentic_harness.shared.identity.models`,
`agentic_harness.shared.identity.service`, `agentic_harness.shared.identity.aws.*`, and
`agentic_harness.shared.identity.integrations.gateway_interceptor` remain compatibility
facades. New internal code uses canonical ownership paths.

The capability depends on Pydantic, `agentic_harness.shared.contracts`, and the
`agentic_harness.shared.config.ConfigModel` primitive. Use the Runtime SDK's
optional `aws` and `oidc` extras for AWS and JWT integrations.

Deploy the reusable AWS resources from
`infra/cloudformation/governance/agentic-identity.yaml`, then compose its outputs in the
consumer's configuration and wiring layer.

## Validation

```bash
uv run --extra dev pytest -q tests/unit/agentic_identity
uv run --extra dev ruff check sdk/runtime/src/agentic_harness/shared/identity \
  tests/unit/agentic_identity
uv run --extra dev ruff format --check sdk/runtime/src/agentic_harness/shared/identity \
  tests/unit/agentic_identity
uv run cfn-lint infra/cloudformation/governance/agentic-identity.yaml
```

Transport certification remains local-first:

```bash
uv run --no-sync python -m example_application.scripts.live_validation.identity_transports_canary \
  --mode local
uv run --no-sync python -m example_application.scripts.live_validation.identity_transports_canary \
  --mode live --region us-west-2 --run-id identity-transport-<run>
```

See [ARCHITECTURE.md](ARCHITECTURE.md),
[DESIGN_PRINCIPLES.md](DESIGN_PRINCIPLES.md),
[BOUNDARIES.md](BOUNDARIES.md), and
[BEST_PRACTICES.md](BEST_PRACTICES.md).
