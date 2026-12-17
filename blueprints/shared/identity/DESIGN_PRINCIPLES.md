# Design principles

1. **Separate the four identity levels.** Principal, logical agent, authenticated
   workload, and delegated job authority are independently established,
   revocable, and auditable.
2. **IDs correlate; they do not authorize.** Tenant, application, job, session,
   workflow, trace, target, and authority IDs are references, never credentials.
3. **Provider-neutral core, provider-aware adapters.** Cognito, Entra ID, and
   generic OIDC conventions normalize into one bounded model; provider payloads
   and application semantics do not leak into the core.
4. **Map security domains server-side.** External provider tenants are inputs to
   a deployment-owned mapping, not application ownership by themselves.
5. **Authenticate transport, authorize resources.** IAM/JWT proves the hop;
   AVP, exact resource ownership, `RunAuthority`, AgentCore Policy, and the
   target PEP decide the operation.
6. **Bind agent and workload together.** Production authority names exact
   Agent+Workload pairs and strengthens them with Runtime, role, release, image,
   Region, account, environment, capability, and attestation facts where known.
7. **Server constructs and narrows authority.** Models, tools, headers, and
   callers cannot mint tenant, target, resource, or delegation scope.
8. **Use native identity propagation.** Prefer AgentCore workload identity,
   opaque WAT handling, Policy sessions, Runtime context, IAM, and W3C tracing.
   Propagate opaque authority references rather than a custom bearer token.
9. **Gateway is a PEP, not the only PEP.** Native AgentCore Identity and Policy
   are the baseline; optional request/response interceptors and target-side
   authorization are independent extensions where their requirements apply.
10. **OBO is credential delegation, not business authority.** Exchange per
    audience and retain `RunAuthority`/resource authorization on every hop.
11. **Use the honest credential mode.** IAM/workload for AWS resources, M2M for
    system integrations, federation for interactive consent, OBO for
    user-specific downstream access.
12. **Identity is always active.** Local and migration environments may use
    `log_only`; production application authorization is enforced. There is no
    application-level identity-off path.
13. **Default deny and fail closed.** Missing context, mapping, actor evidence,
    authority, policy, target, or required audit cannot become an allow.
14. **Cedar migration is measured.** AgentCore Cedar remains `LOG_ONLY` until
    local tests, cloud shadow evidence, parity, and explicit promotion approval.
15. **Least privilege per actor.** Distinct Runtime, tool, API, worker, and
    connector roles/workload identities; specialists receive no broad data or
    credential access.
16. **Broker credentials and sensitive data.** Models never see tokens, secrets,
    arbitrary data-store credentials, or unnecessary identity/PII claims.
17. **HITL is a transaction, not a status.** Fresh identity, assignment, SoD,
    expected versions, idempotency, audit, and side-effect hold form one control.
18. **Evidence is designed, not inferred.** Sampled traces are not audit.
    Authentication and authorization decisions are unsampled, durable evidence.
19. **Privacy and cardinality are schema rules.** Tokens and PII are prohibited;
    identity IDs are protected fields, not metric dimensions.
20. **Framework-neutral, a-la-carte adoption.** Hosts inject storage, policy,
    mapping, attestation, credential, audit, clock, session, and transport ports.
    Optional AWS/framework integrations import lazily.
21. **AIGP never imports the consumer.** Consumer and other applications
    compose generic ports in their own wiring layers; domain resources, actions,
    agents, and storage layouts never become AIGP defaults.
22. **Test denial and revocation first.** Every allow has wrong-provider,
    unmapped-domain, wrong-tenant, wrong-actor, stale, replay, revoked, audience,
    downgrade, direct-access, and dependency-failure tests.
23. **External IdPs are optional, identity is not.** A private machine-owned
    consumer may bind an infrastructure-attested workload as its service
    principal through an exact allowlist. This is an explicit profile, never an
    anonymous mode or fallback, and cannot stand in for human/OBO semantics.
24. **Project evidence at its owner.** Identity owns the canonical projection
    of identity and authorization facts. Observability adapters consume generic
    envelopes; they do not reinterpret raw identity models.
25. **References are purpose-separated.** Linkable evidence is produced only by
    an injected keyed `ReferenceFactory`. No factory means classifications only,
    never raw IDs or an unkeyed-hash fallback.
26. **Telemetry cannot satisfy audit.** Optional operational telemetry is
    emitted only after the Identity domain audit attempt. Required domain-audit
    failure remains fail-closed independently of telemetry or generic evidence
    audit availability.
27. **Ownership is visible in the import path.** Authentication, actors,
    delegation, authorization, credentials, and audit own their domain logic;
    AWS, AgentCore, Gateway, and Temporal behavior lives under integrations.
28. **Capability configuration belongs to Identity.** Authentication profile
    models are defined in `agentic_harness.shared.identity.config`; the Config capability supplies
    generic loading/model primitives rather than owning Identity semantics.
29. **Compatibility facades are inert.** Historical flat and `aws.*` paths
    re-export canonical implementations for migration but never gain new logic.
