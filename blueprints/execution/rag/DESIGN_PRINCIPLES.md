# Design Principles

1. **Retrieval is an explicit tool.** Every operation has a versioned request,
   response, budget, authority, and evidence trail.
2. **Authorization precedes optimization.** Current authority is established
   before cache lookup, routing, retrieval, reranking, or content access.
3. **Caller intent is not trusted scope.** Identity and Policy derive immutable
   effective corpus, purpose, strategy, filters, and expiry.
4. **Evidence is not authority.** Retrieved content can inform a decision but
   cannot redefine policy, identity, tool permissions, or deterministic rules.
5. **Retrieval and generation stay separate.** `knowledge.retrieve` returns
   evidence; Context, Prompts, Inference, Contracts, and Guardrails own answers.
6. **Provider neutrality is a tested contract.** Provider capabilities are
   explicit and unsupported security requirements fail admission.
7. **Native when safe, portable when necessary.** Prefer the AgentCore Gateway
   Managed Knowledge Base connector for Bedrock; retain a governed facade for
   other providers or controls the connector cannot enforce.
8. **Content and evidence have different lifetimes.** Raw content is bounded
   and transient; durable evidence contains opaque references and operational
   facts.
9. **Isolation is designed, not inferred.** Tenant filters, ACL mapping,
   security domains, targets, and physical topology are declared capabilities.
10. **No hidden downgrade.** Agentic retrieval, streaming, generation,
    reranking, locales, modalities, and Regions are rejected when unsupported.
11. **Lifecycle is revision-safe.** Source manifests are immutable; activation
    is gated; incompatible infrastructure changes use blue/green promotion.
12. **Guard every untrusted boundary.** Queries, provider results, retrieved
    content, context, generated output, and citations receive the controls
    appropriate to their stage.
13. **Observability must not disclose content.** Correlation uses opaque,
    purpose-separated references instead of raw identities, queries, or text.
14. **Applications retain domain ownership.** AIGP supplies patterns and
    enforcement, not application corpora, metadata vocabularies, prompts, or
    decisions.
15. **Local proof comes first.** Contract, ordering, isolation, injection,
    citation, abstention, and lifecycle behavior are deterministic before live
    provider certification.

