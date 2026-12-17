# Trust boundaries

## Certification boundary

Identity owns its declarative manifest and consumer-side Contracts/Config
proofs. The Testing capability owns adapter execution, budgets, evidence, and
reporting; applications own IdP, actor catalog, resource, and adoption probes.
Manifest registration never authenticates or authorizes a caller, and runtime
Identity modules must not import `agentic_harness_testing`.

| Boundary | Authenticates | Authorizes | Propagates | Must not propagate |
|---|---|---|---|---|
| IdP -> ingress | Cognito, Entra ID, or configured OIDC signature/issuer/audience/client/time/scope | Provider-tenant allowlist and selected endpoint profile | bounded normalized claims and hashed evidence refs | raw token, UPN/email/name, full groups/provider event |
| Ingress -> application domain | verified provider identity | deployment-owned provider-domain -> `security_domain_id` mapping | pseudonymous `PrincipalIdentity` | caller-selected tenant/security domain |
| Private workload -> ingress (no external IdP) | trusted AWS/AgentCore workload resolver | exact workload/role/Runtime allowlist and configured `security_domain_id` | pseudonymous service `PrincipalIdentity` plus attestation metadata | caller headers, self-asserted role/account/tenant, human identity claims |
| API/MCP -> application resource | OIDC or IAM transport | AVP, exact `ResourceContext`, ownership, initial/current `RunAuthority` | principal + opaque application/job/authority refs | full claims, bearer/refresh token |
| Application -> durable job | API workload + initiating principal | purpose, actor/action/resource/target scope | authority id/version, job, policy-session and trace refs | token, authority document, PII |
| Durable handoff -> receiving worker | receiving workload identity; then trusted authority restoration | exact stored authority version and propagated binding equality | opaque job/authority/version hints | principal reconstructed directly from message fields |
| System scheduler -> no-user workload | attested workload identity | short-lived `SystemAuthorityPolicy` scoped to exact agent/workload/action/resource | isolated job and authority references | fabricated human identity or ambient broad authority |
| Durable worker -> Runtime | worker role/transport identity | current authority version and exact Runtime actor | opaque delegation and W3C context | user token, broad parent credentials |
| Runtime -> Gateway | AgentCore/IAM workload identity | exact Agent+Workload binding, Gateway access, selected target | policy-session, authority refs, allowlisted trace context | self-asserted workload/Gateway facts, WAT handling |
| Gateway request PEP | configured IAM/JWT boundary and deployment-attested Gateway | exact target/action/resource/actor/authority plus Cedar shadow decision | allowlisted operation context | caller credentials, raw claims, arbitrary headers |
| Gateway -> Runtime/API/MCP/tool | Gateway execution role/native service identity | target resource policy and repeated target-side authorization | managed transport identity + opaque refs | Gateway allow treated as final resource allow |
| Target -> data/memory/cache | target workload identity | tenant/owner/namespace/resource action and current authority | bounded resource and decision refs | arbitrary table key/S3 URI, cross-domain cache key |
| Target -> AWS service | exact IAM role/SigV4 | IAM/resource/KMS policy and application authorization | AWS request plus bounded STS attribution | user bearer token |
| Target -> external user resource | target workload + OBO resource token | exact audience/resource/scopes, consent, authority | protocol-required short-lived token inside trusted adapter | token in prompt/log/result or forwarded to another audience |
| Target -> external system resource | target workload + M2M token | exact audience/resource/scopes and authority | protocol-required short-lived token inside trusted adapter | user token or shared broad credential |
| Reviewer -> HITL | fresh enterprise OIDC + step-up context | role, assignment, SoD, state/version, narrow release authority | pseudonymous reviewer/evidence/audit refs | token, name/email, unaudited identity text |
| Response release | target workload or buffered response interceptor | current authority, response contract/classification | approved/redacted response | unauthorized fields or stale decision |
| Identity -> operational telemetry | application-composed generic `TelemetrySink` | write-only destination policy | bounded classifications and purpose-separated `SafeReference` values | raw IDs/ARNs, credentials, PII, high-cardinality metric dimensions |
| Identity -> domain audit | Identity-owned durable `AuditSink.write` | required audit policy and fail-closed enforcement | unsampled `AuditEvent` with bounded protected references | sampled-only evidence or telemetry success treated as audit success |
| Identity -> cross-capability evidence audit | optional generic `AuditSink.append` | consumer-owned durable evidence policy | immutable `EvidenceEnvelope` | replacement of the Identity domain audit/outbox |

## Component identity inventory

- **External human/service:** provider-neutral principal normalized from Cognito,
  Entra ID, or generic OIDC; provider tenant is mapped server-side.
- **Private service without external IdP:** attested workload normalized as the
  service principal through an exact deployment allowlist; it does not represent
  an end user or reviewer.
- **Application/API host:** its own workload role plus application composition;
  it is not the initiating human.
- **Logical agent:** immutable agent/version/release/capability facts.
- **Runtime workload:** distinct AgentCore workload and IAM role per deployed
  supervisor/specialist where possible.
- **Durable worker:** Temporal/queue/worker transport identity, separate from
  initiating principal and delegated authority.
- **Gateway:** authenticated ingress identity plus deployment-attested Gateway
  ARN/account/Region; outbound calls use the Gateway execution role.
- **Tools/API/MCP targets:** their own workload identities and repeated PEPs.
- **External connectors:** explicit workload, M2M, federation, or OBO profile
  with target audience/scopes and allowed workloads.
- **Stores/memory/cache:** broker or tightly scoped workload identity; IDs and
  namespaces are not authentication.
- **HITL reviewer:** fresh enterprise principal and policy evidence, separate
  from the processing agent/workload.
- **Operator/e2e:** explicit operator/assumed role recorded in deployment audit,
  never treated as an application user.

## Ownership boundary

AIGP defines identity semantics, portable evidence, PEP protocols, and
AWS adapters. The consuming application defines provider mappings, resources,
ownership, actions, actor catalog, delegation scope, and connector credential
choice. An application adapter may depend on both packages; AIGP must
never import application/domain modules.

Identity depends only on the generic evidence contracts. It does not import
`agentic_harness.shared.observability`; an application composition layer injects the
`ReferenceFactory`, `TelemetrySink`, and optional generic evidence `AuditSink`.
The source identifier is visible only to Identity and the trusted reference
factory. Downstream sinks receive classifications and opaque references.

## Internal ownership boundary

| Owner | Owns | Must not own |
|---|---|---|
| `authentication` | principal verification, normalization, ingress profiles | AWS client construction, application resources |
| `actors` | logical agent, workload and attestation ports | delegation or resource policy |
| `delegation` | job references, RunAuthority and bounded propagation | credentials or application workflow state |
| `authorization` | resource decisions, authorizers and enforcement service | provider token verification |
| `credentials` | trusted-adapter credential result values | token persistence or provider APIs |
| `audit` | Identity domain audit and evidence projection | observability backend initialization |
| `integrations/agentcore` | native AgentCore context and Token Vault | application authorization policy |
| `integrations/aws` | AVP, DynamoDB, Firehose, SigV4 and AWS attestation | provider-neutral domain semantics |
| `integrations/gateway` | optional Gateway extension PEP | mandatory AgentCore Identity/Policy behavior |

`config.py` owns Identity-specific configuration models and imports only the
generic `ConfigModel` primitive from `agentic_harness.shared.config`. Compatibility facades may
re-export symbols but contain no new policy or provider behavior.

`delegation` also owns the provider-neutral restoration and system-authority
mechanisms. `AuthorityIdentityResolver` depends on `RunAuthorityStore`;
`AuthorityPrincipalFactory` is supplied by composition; and
`SystemWorkloadAuthorityScope` consumes an application-defined
`SystemAuthorityPolicy`. The application still owns which resources, actions,
agents, workloads, tenants, and policy versions are permitted. The reusable
scope owns exact issuance: it binds the current agent/workload evidence,
constructs non-compatibility `ActorBinding` and `ActorScopedGrant` records, and
maps only unambiguous action/resource inputs into explicit permission pairs.
It rejects missing actor evidence and ambiguous many-to-many scope instead of
issuing a legacy authority that `ENFORCE` cannot trust.
