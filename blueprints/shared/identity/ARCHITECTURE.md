# Architecture

The identity capability separates human/service authentication, logical agent
identity, authenticated compute, and delegated job authority. These facts are
joined at policy enforcement points; they do not inherit trust from one another.

## Certification architecture

The declarative manifest under `certification/` fingerprints Identity and names
local, trust-boundary architecture, and contract adapters. Identity owns the
consumer-side proofs for its Contracts and Config dependencies. The Testing
capability executes the adapters externally; registration adds no authentication
interceptor, policy decision, provider client, or network hop.

The editable AWS-style source is
[identity-architecture.drawio](identity-architecture.drawio), with the rendered
view in [identity-architecture.svg](identity-architecture.svg).

![Identity architecture](identity-architecture.svg)

The AWS diagram remains the runtime/deployment view; this refactor changes
internal ownership only and does not add a service, interceptor, or network hop.

## Internal module architecture

```text
config.py ──────────────────────────────────────────────────────────────┐
context.py ──────────────────────────────────────────────────────────┐  │
                                                                      │  │
authentication/ ── PrincipalIdentity + verified provider evidence     │  │
actors/ ────────── AgentIdentity + WorkloadIdentity + ActorBinding     │  │
delegation/ ────── JobIdentity + RunAuthority + opaque propagation     │  │
        │             + trusted restoration + scoped system authority │  │
        │                                                             │  │
        └──────────────► authorization/ ◄─────────────────────────────┘  │
                         exact resource decisions + enforcement          │
                                      │                                  │
                                      ▼                                  │
                                  audit/ ◄────────────────────────────────┘
                         durable domain audit + generic evidence

credentials/ contains values that stay inside trusted credential adapters.

integrations/agentcore ──► native AgentCore identity/context/Token Vault
integrations/aws ─────────► AVP, DynamoDB, Firehose, SigV4, AWS attestation
integrations/gateway ─────► optional request/response extension PEP
```

Provider-neutral domains never import `integrations.*` to initialize an AWS
client. Every AWS client is lazy or injected. Provider adapters depend inward
on the generic models and ports.

`agentic_harness.shared.identity.config` owns `BaseAuthConfig`,
`BaseOidcAuthConfig`, `BaseCognitoAuthConfig`, and `BaseWorkloadAuthConfig`.
Application settings compose or inherit those models;
the shared Config capability supplies only the generic mutable `ConfigModel`.

Historical flat modules remain facades for one compatibility window:

```text
models.py       -> authentication/actors/delegation/authorization/audit models
service.py      -> authorization/service.py
protocols.py    -> domain-owned ports
aws/*           -> integrations/aws/* or integrations/agentcore/*
oidc.py         -> authentication/oidc.py
propagation.py  -> delegation/propagation.py
```

## Logical flow

```text
Cognito | Entra ID | generic OIDC       OR       AWS/AgentCore workload
        │ verified access token                     │ trusted resolver evidence
        ▼                                           ▼
OIDC ingress profile                       Private workload profile
  cryptographic + relying-party checks       exact workload/role/runtime allowlist
  bounded claim normalization                configured security_domain_id
        └──────────────┬────────────────────────────┘
                       │ PrincipalIdentity + PII-minimized evidence
        ▼
Application PEP + AVP
  resolve exact resource ownership
  issue/load current versioned RunAuthority
        │ opaque JobIdentity + authority id/version only
        ▼
AgentCore Runtime
  logical AgentIdentity + authenticated WorkloadIdentity
        │ exact ActorBinding
        ▼
AgentCore Gateway managed boundary
  IAM/JWT + AgentCore workload identity + exact target/action/resource
  optional IdentityService application preflight + Cedar LOG_ONLY decision
        │ allowlisted context only
        ▼
Specialist/tool/API/MCP target PEP
  repeat authorization with target workload and resource context
        │
        ├─ IAM/workload credential -> AWS resource
        ├─ M2M credential          -> system-owned external resource
        └─ OBO credential          -> user-specific downstream resource
```

## Four identity levels

```text
IdentityContext
├── PrincipalIdentity
│   ├── pseudonymous subject_key
│   ├── provider/issuer/provider-tenant
│   ├── application security_domain_id
│   ├── client/scopes/roles
│   └── bounded authentication evidence
├── AgentIdentity
│   ├── logical agent and version
│   ├── Runtime/release/image
│   └── capability set
├── WorkloadIdentity
│   ├── workload/AgentCore ARN/IAM role
│   ├── account/Region/environment
│   └── attestation source
└── JobIdentity
    ├── job/application reference
    ├── authority id/version
    └── policy session id
```

The current agent and workload form one `ActorBinding`. Production authorities
use exact Agent+Workload pairs, optionally strengthened with Runtime ARN, IAM
role, release, image digest, Region, account, environment, capabilities, and
attestation source. Legacy independent lists are read only as marked
compatibility bindings during migration.

## Provider-neutral ingress profiles

The OIDC and private-workload paths are exclusive deployment profiles. A failed
or absent OIDC credential never falls through to workload or API-key
authentication, and workload mode never derives identity from request headers.

`OidcTokenVerifier` verifies the cryptographic and relying-party boundary before
`OidcClaimNormalizer` maps provider conventions:

| Portable field | Entra ID default | Cognito default | Generic OIDC default |
|---|---|---|---|
| Immutable subject | `oid`, then `sub` | `sub` | `sub` |
| Provider tenant | `tid` | `custom:provider_tenant_id`, then `tenant_id` | `tenant_id` |
| Roles | `roles` | `cognito:groups`, then `roles` | `roles` |
| Authentication context | `acr`/`acrs`, then `amr` | `acr`, then `amr` | `acr`, then `amr` |
| Session reference | `sid` | `origin_jti`, then `sid` | `sid` |

Claims can be configured per issuer. The normalized model keeps only approved
fields and hashes token/session/event references. `StaticSecurityDomainMapper`
then uses a deployment-owned `<provider-kind>:<provider-tenant-id>` mapping.
This prevents an external tenant string, request header, model output, or tool
argument from selecting an application security domain.

Without an external IdP, `authenticate_workload` converts an already-attested
`WorkloadIdentity` into a service `PrincipalIdentity` only when an exact
deployment allowlist matches its workload ID, IAM role, AgentCore workload ARN,
or Runtime ARN. The consuming host owns the trusted resolver and configured
security domain. This mode is suitable for private machine-owned workflows; it
does not provide end-user attribution, consent, step-up, reviewer identity, or
OBO subject semantics.

Cognito is an optional implementation of the OIDC branch:

```text
enterprise OIDC/SAML IdP ─optional federation─► Cognito user pool
native/admin-created user ─────────────────────► Cognito user pool
                                                  │ short access JWT
                                                  ▼
                                API / AgentCore JWT ingress
                                                  │ verified PrincipalIdentity
                                                  ▼
                                GetWorkloadAccessTokenForJWT
                                                  │ opaque JWT-bound WAT
                                                  ▼
                                GetResourceOauth2Token
                                  exact provider + scope + audience
```

Direct enterprise-issuer to AgentCore JWT ingress is the same branch with the
Cognito box omitted. Neither choice changes `RunAuthority`, actor binding,
target authorization, or audit semantics.

## Authorization composition

Delegated identity restoration has a separate trust boundary from propagation:

```text
authenticated receiving workload
  + propagated job/authority/version hints
                    │
                    ▼
AuthorityIdentityResolver
  ├─ load latest immutable successor from trusted RunAuthorityStore
  ├─ require propagated version to match that successor
  ├─ verify job/application/status/time bindings
  └─ reject missing, stale, revoked, or mismatched required authority
                    │
                    ▼
AuthorityPrincipalFactory
  └─ project the initiating principal from the trusted authority record
```

The factory is injectable so an adopter can choose its principal projection,
but it receives the trusted authority rather than untrusted propagated values.
Provider-neutral delegation code depends only on Identity models and ports.

No-user work uses an explicit, bounded authority rather than an ambient
privileged principal:

```text
attested WorkloadIdentity + application SystemAuthorityPolicy
                    │
                    ▼
SystemWorkloadAuthorityScope.bind()
  ├─ create service principal and isolated JobIdentity
  ├─ bind the exact AgentIdentity + WorkloadIdentity
  ├─ issue ActorScopedGrant with explicit action/resource pairs
  ├─ optionally persist it through RunAuthorityStore
  └─ revoke/complete it when the context exits
```

This pattern applies to scheduled, evaluation, maintenance, and other
machine-owned work. The issued authority contains no legacy independent
agent/workload/action/resource lists, so `RunAuthorityAuthorizer` can evaluate
it in `ENFORCE` without compatibility authorization. Ambiguous many-to-many
action/resource policy inputs fail closed rather than becoming a Cartesian
permission set. This pattern does not claim end-user attribution, consent, or
OBO.

Every protected operation evaluates:

```text
verified PrincipalIdentity
+ exact current-hop ActorBinding
+ current RunAuthority and pinned authority version
+ action
+ exact ResourceContext and target
+ security-domain/ownership equality
+ policy, contract, target-definition, and release versions
+ bounded InvocationContext risk/freshness/replay evidence
```

`IdentityService.authorize` is the reusable policy/audit seam. Hosts inject
resource resolution, authority storage, AVP, audit, metrics, clocks, and target
adapters. The core does not import application models or encode application
actions.

`RunAuthority` is the durable delegation object:

- server-issued, immutable, versioned, revocable, and time-bounded;
- scoped to one initiating principal and application security domain;
- constrained through `ActorScopedGrant` and explicit `ActorPermissionScope`
  pairs so each exact actor owns only its permitted action/resource
  combinations, targets, purpose, and policy/release versions;
- narrowed, never widened, when delegated to a specialist or tool;
- referenced through opaque IDs in queues, traces, Gateway calls, and workflow
  history.

Legacy authorities retain authority-wide actor/action/resource fields for
read compatibility. A scoped authority cannot mix those fields with
`actor_grants`, preventing a multi-worker job from creating an accidental
cross-product of actor privileges. Legacy grant lists migrate only when one
side is singular or equal-length lists can be paired by position; ambiguous
lists fail closed. Independent legacy agent/workload lists remain visible as
compatibility bindings only for migration. The reusable authorizer always
rejects those bindings in `ENFORCE`; `LOG_ONLY` is the bounded migration path
for observing and rotating legacy records. A host cannot opt an enforcing
authorizer back into Cartesian compatibility authorization.

## Enforcement points

| Boundary | Transport authentication | Resource authorization |
|---|---|---|
| Public API/MCP ingress | OIDC, IAM, or a separately deployed transition profile | AVP + resource ownership + initial/current RunAuthority |
| Private machine ingress without external IdP | attested AWS/AgentCore workload plus exact allowlist | AVP + configured security domain + initial/current RunAuthority |
| Runtime invocation | AgentCore/IAM Runtime identity | exact Agent+Workload ActorBinding + authority |
| Gateway request | configured IAM/JWT + managed AgentCore identity | exact Gateway deployment, target, action and native Policy; optional application preflight adds actor/resource/authority policy |
| Target request | target workload identity | repeated target-side authorization and contract check |
| Response release | target or optional buffered response interceptor | repeated release authorization and redaction |
| Data/memory/cache | workload identity | exact tenant/namespace/resource authorization; cache hits never bypass policy |
| HITL | fresh reviewer OIDC identity | assignment, role, separation of duties, state/version, and narrow release authority |

Gateway deployment metadata supplies the expected Gateway ARN, account, Region,
and target context. Caller-provided headers cannot assert these facts. Native
AgentCore Identity and Policy do not require a custom interceptor. When an
application deliberately configures an interceptor extension, request,
response, and bootstrap failures are fail-closed where that extension is
active. AgentCore Cedar remains `LOG_ONLY` until local policy tests, cloud
shadow evidence, zero unexplained decision differences, and explicit approval
permit a separate promotion.

## AgentCore identity and downstream credentials

AgentCore Identity supplies workload identity and Token Vault credential
providers. It does not replace application authorization.

```text
Internal A -> B:
  AgentCore/IAM transport identity
  + exact ActorBinding
  + RunAuthority delegation

User-specific external call:
  current target workload
  + valid initiating user subject token/consent
  + target-specific OBO exchange
  + exact audience/resource/scopes

System-owned external call:
  current target workload
  + M2M credential provider
  + exact audience/resource/scopes
```

For multi-agent OBO, Agent A obtains a token for Agent B; Agent B performs a new
exchange for the downstream audience. Tokens are not forwarded across audiences.
Interactive `USER_FEDERATION`, OBO, M2M, and AWS IAM are distinct target
profiles. The service-managed WAT stays opaque.

## Evidence plane

The evidence chain joins identity, authorization, tracing, and AWS audit without
placing credentials or PII in telemetry:

```text
IdentityContext + authorization decision
  │
  ├─ Identity domain AuditEvent
  │    └─ required durable AuditSink.write
  │         failure in ENFORCE -> deny/fail closed
  │
  └─ IdentityEvidenceProvider
       ├─ bounded classifications
       └─ raw identifiers -> injected ReferenceFactory
                            -> purpose-separated SafeReference
              ├─ optional TelemetrySink.event (best effort)
              └─ optional generic AuditSink.append
                   (cross-Harness evidence, not a replacement for domain audit)
```

Identity never imports an observability implementation. The shared Contracts
package supplies only immutable envelope/reference values and structural sink
protocols. A consumer composition layer can therefore connect Identity to any
telemetry implementation without reversing the dependency.

The reference factory is the only component allowed to see a source identifier
for operational projection. It produces opaque, purpose-separated references
with environment, security-domain, algorithm, key-version, and purpose-version
metadata. If no factory is configured, evidence contains classifications only.

Response-release enforcement uses the same path: authorize and write durable
domain audit first, then project
`identity.response-release.allowed|denied` evidence. Operational telemetry may
be sampled. Authentication and authorization domain audit is unsampled and
durable through the outbox/Firehose/Object-Lock path. Metrics use bounded
dimensions such as provider kind, action class, agent class, outcome, reason
class, environment, and risk band; opaque references stay in protected logs,
spans, and audit records.

## Consumer adoption

An application is a consumer, not part of the reusable identity model:

```text
agentic-identity ports and AWS adapters
        ▲
        │ composed by
src/example_application/app/identity_wiring.py
        ├── issuer/provider profile
        ├── provider domain -> consumer tenant mapping
        ├── consumer resource resolver and AVP actions
        ├── exact supervisor/specialist/tool actor catalog
        ├── tenant-scoped authority issuance
        └── connector choice: IAM | M2M | OBO
```

Consumer APIs and stores always use the trusted principal's mapped tenant.
Consumer agents inherit the reusable authority, actor-binding, Gateway,
credential, audit, and propagation behavior, while consumer-specific phases,
resource names, storage keys, policy actions, and connector semantics remain in
the application layer.
