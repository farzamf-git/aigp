# Design Principles

1. **Application state remains authoritative.** Memory is context and learning,
   never the system of record for domain decisions.
2. **Curate before retaining.** Raw interaction history does not automatically
   become trusted long-term memory.
3. **Isolate by construction.** Tenant/actor namespace boundaries and bounded
   template variables are explicit contracts.
4. **Retrieval is advisory.** Results are structured, scored, provenance-bearing
   records that consumers must sanitize and label.
5. **Version every publication.** A logical memory has immutable revisions and
   conditional lifecycle transitions.
6. **Idempotency survives retries.** Stable request identifiers and client
   tokens make recovery safe across partial failures.
7. **Provider mechanics are replaceable.** Core protocols work offline; AWS is
   an adapter, not a dependency of the domain model.
8. **Managed features are modeled, not hidden.** Every AgentCore memory strategy
   and resource security/lifecycle option has a first-class specification.
9. **Observability without disclosure.** Hooks expose operational facts, never
   memory payloads, queries, or identity-bearing namespace values.
10. **Fail deliberately.** Invalid configuration and durable publication fail
    closed; applications explicitly choose where advisory reads may degrade.
11. **Identity is injected, not embedded.** The same authorization contracts
    work with no external IdP or with Cognito, enterprise OIDC, and AgentCore
    Identity adapters supplied by the host.
12. **Lifecycle state reflects provider reality.** A revision is not marked
    invalidated or superseded until its provider record has been removed.
