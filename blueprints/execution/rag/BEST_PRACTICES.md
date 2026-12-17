# Best Practices

## Corpus design

- Keep authoritative external knowledge in RAG and conversational working or
  curated experience in Memory.
- Never place transactional application records, raw customer submissions,
  secrets, credentials, or unapproved review notes into a shared corpus.
- Define corpus purpose, owner, classification, source policy, retention,
  deletion, tenancy, locale, modality, citation, cache, and evaluation profiles.
- Use immutable source versions, checksums, provenance, approval state,
  effective dates, and supersession metadata.
- Treat managed defaults for parsing, chunking, embeddings, and reranking as
  explicit versioned choices.

## Ingestion

- For controlled S3 sources, use isolated intake, quarantine, and approved
  publication prefixes. The Knowledge Base role reads only the approved prefix.
- Scan for malware, secrets, credentials, prohibited PII, unsupported MIME
  types, decompression bombs, duplicate sources, and incomplete metadata before
  publication.
- Pre-redact sensitive data before ingestion. Guardrails do not sanitize raw
  Knowledge Base retrieval references.
- Validate PDFs with tables, scans, figures, and complex layouts against the
  chosen parser/chunking profile before activation.
- Remember that chunking configuration can require data-source or Knowledge
  Base replacement. Record the choice in the corpus revision.
- Reconcile expected sources, indexed sources, failures, deletions, and
  tombstones after every ingestion.

## Retrieval

- Use `Retrieve` when AIGP owns validation, context compilation, prompt
  construction, model selection, and structured output.
- Keep provider-native generation disabled for the canonical retrieval tool.
- Bound query length, result count, context size, provider calls, latency, and
  cost. The Bedrock retrieval input limit and current service quotas must be
  validated against the deployed SDK/service model.
- Prefer semantic retrieval for conceptual questions and hybrid retrieval,
  where supported, for exact identifiers, clauses, numbers, and terms.
- Apply approval state, effective date, locale, jurisdiction, product, source
  type, tenant, and ACL filters before semantic search.
- Retrieve a bounded candidate set, validate and optionally rerank once, then
  retain a smaller evidence set. Do not rerank twice by default.
- Tune score thresholds with representative evaluation data. Never lower a
  threshold automatically because a query returned no results.
- Require source diversity when duplicated documents could dominate results.

## Multi-tenancy and authorization

- Build tenant, group, and ACL filters only from verified server-side Identity
  and Policy context.
- Never forward raw IdP claims, tokens, group lists, or caller filters directly
  to the retrieval provider.
- Fail closed when identity-to-source mapping is missing, ambiguous, stale,
  reassigned, truncated, or outside the approved issuer/domain mapping.
- Do not mix ACL-enabled and non-ACL sources in one restricted Knowledge Base.
- Use separate targets or Knowledge Bases for materially different security
  domains, classifications, or source identity namespaces.
- Providers without pre-retrieval filtering cannot serve metadata-partitioned
  restricted corpora.
- Test leakage with an authorized canary and a forbidden canary. An empty result
  alone does not prove the retriever was functioning.

## Gateway

- Keep AgentCore Gateway as the authenticated network and policy boundary.
- Use the native Managed Knowledge Base target for Bedrock when its certified
  capabilities satisfy the corpus requirements.
- Pin the `bedrock-knowledge-bases` connector to a certified semantic version
  and use the `Retrieve` configuration for the retrieval-only capability.
- Hide Knowledge Base IDs and protected retrieval parameters in target
  configuration or trusted request stages.
- Expose only `$.retrievalQuery.text` and, when required, `$.userContext`.
  Construct `userContext` in the application from verified Identity and Policy
  state; Gateway does not derive it from caller IAM.
- If an adopter needs Gateway interceptor extensions, contribute RAG stages to
  the shared dispatcher; do not assume the native connector performs AIGP
  normalization or attach a competing RAG-only interceptor.
- Run production Gateway Policy in enforcement mode and authorize the exact
  target, operation, corpus, purpose, actor, and authority version.
- Apply user/agent/target TPM and RPM plus temporal/budget policy.
- Fail closed when request authorization, response validation, guardrails, or
  evidence creation is unavailable. Do not fall back directly to the provider.

## Guardrails and prompt-injection resistance

- Treat every retrieved chunk as untrusted content even after ingestion scans.
- Pre-screen queries and retrieved content with `ApplyGuardrail` or an
  equivalent injected port.
- When calling Bedrock inference, wrap the user query with the `query`
  qualifier and every retrieved evidence block with `grounding_source`.
- Pin a numbered guardrail version. Never use mutable `DRAFT` in production.
- Enforce the required guardrail with IAM condition keys or account/organization
  enforcement so callers cannot omit it.
- Set production guardrail trace to disabled. Diagnostic trace can expose the
  original sensitive match.
- Do not use asynchronous guardrail streaming for PII-sensitive or
  compliance-critical paths.
- Contextual grounding supplements citation and deterministic release checks;
  it is not universal proof for multi-turn or agentic answers.

## Citations and abstention

- Preserve corpus, revision, source revision, chunk, page/section/range, and
  claim references separately from content.
- Require high-impact structured fields to reference authorized evidence when
  the corpus contract demands it.
- Reject citations outside the current evidence set, invented locations,
  inactive/tombstoned sources, and citations lost during output structuring.
- Perform fresh authorization for document-content expansion; prior citations
  are not access tokens.
- Abstain on insufficient, conflicting, stale, unsafe, unauthorized, or
  unsupported evidence.

## Caching

- Validate current authority before every lookup, including a warm cache hit.
- Include security domain, authority version, corpus and revision, provider
  target version, strategy, filter digest, query digest, guardrail version, and
  contract version in the cache key.
- Keep content and content-free evidence in separately governed storage.
- Re-run freshness, guardrail, citation, and release checks on hits.
- Revoke entries on authority, ACL projection, corpus activation, provider
  target, source state, or guardrail revision changes.
- Disable content caching by default for real-time ACL-sensitive corpora until
  every hit can prove fresh authorization.

## Bedrock Managed Knowledge Bases

- Use a dedicated Bedrock service role with source-account and source-ARN
  confused-deputy protection.
- Scope source access to exact buckets/prefixes and vector-store permissions to
  exact resources where the service supports it.
- Use customer-managed KMS keys when classification, tenant separation, or
  compliance requires them; include source, transient ingestion, store, and
  session encryption considerations.
- Wait for IAM propagation with bounded retry; do not use unbounded sleeps.
- Poll ingestion to a terminal state and report processed and failed counts.
- Verify retrieval with several representative queries before activation.
- Enable CloudTrail Knowledge Base data events explicitly; retrieval is not
  covered by management events alone.
- Do not log full Bedrock retrieval responses because raw references may contain
  sensitive source content.
- Validate Region support, provider capabilities, quotas, IAM action scoping,
  connector availability, and SDK request shapes at deployment readiness.
- Grant the Gateway role `bedrock:GetKnowledgeBase` and `bedrock:Retrieve` on
  the exact Knowledge Base. When the Knowledge Base uses a customer-managed
  key, also grant `kms:Decrypt` and `kms:DescribeKey` on that exact key.
- Use the connector's `GATEWAY_IAM_ROLE` credential provider shape. Do not add
  unsupported nested IAM-provider objects or unsupported
  `guardrailConfiguration` fields to the `Retrieve` target configuration;
  compose Guardrails through the shared Gateway and application controls.

## Lifecycle and operations

- Separate content revision from infrastructure revision.
- Use blue/green Knowledge Bases and Gateway targets for incompatible parser,
  chunking, embedding, encryption, isolation, provider, or schema changes.
- Promote logical aliases only after ingestion, security, quality, leakage,
  observability, and rollback checks pass.
- Use Durable workflows for ingestion, activation, rollback, and deletion;
  checkpoint provider job IDs and use stable idempotency keys.
- Require HITL approval for high-classification activation, governed quality
  overrides, emergency rollback, and disputed evidence.
- Readiness fails when no active, evaluated, authorized revision exists.

## Evaluation and observability

- Evaluate retrieval quality, grounded-answer quality, security, and operations
  separately.
- Include direct lookup, conceptual, exact-clause, multi-hop, irrelevant,
  insufficient, contradictory, superseded, future-dated, unauthorized,
  injected, citation-mismatch, stale-ingestion, and deletion cases.
- Use deterministic security gates even when an LLM judge or managed Bedrock
  evaluation is available.
- Record operation, decision, count, score bucket, latency, cost, cache outcome,
  revision, and opaque trace/identity/policy references.
- Never emit raw query, retrieved content, document body, bearer/OBO token,
  direct identity, provider payload, or PII-bearing URI.
- Correlate application traces, Gateway requests, provider request IDs,
  CloudTrail data events, and downstream inference with a trace-link map rather
  than promising one physical distributed trace.
